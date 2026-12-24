"""Background webhook processing worker (Task 3.4).

PostgreSQL is the durable queue. The worker polls for eligible receipts,
claims a batch in a short transaction (committed before any external
call, so no database lock is held during processing), then dispatches
each receipt in its own session/transaction with bounded concurrency.

Delivery is at-least-once: a crash after a business write but before the
outcome commit can re-run the handler. All handlers used here are
idempotent (Task 3.2 lifecycle/sync rules), so re-runs converge.

Failure policy:

- IGNORED outcomes and permanent errors -> terminal, no retry.
- Transient errors -> RETRY with exponential backoff persisted on the
  row (survives restarts), or FAILED once attempts are exhausted.
- Unknown exceptions -> treated as transient (bounded), logged by type
  only. One receipt never stops the batch (exception isolation).
- Stale ``processing`` rows (expired lease) become claimable again on
  the next poll; recovery needs no separate sweeper.

The worker is a standalone process (``codescope.webhook_worker``). It
never runs inside the FastAPI request lifecycle.
"""

from __future__ import annotations

import asyncio
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_webhook_receipt
from codescope.services import webhook_receipt_store as store
from codescope.services.webhook_dispatcher import IGNORED, DispatchOutcome, WebhookDispatcher
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    TransientProcessingError,
    UnknownInstallationError,
    UnknownRepositoryError,
    UnsupportedEventError,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from codescope.config import Settings

logger = get_logger(__name__)


def compute_retry_delay_seconds(
    attempt_count: int,
    *,
    initial_delay_seconds: float,
    max_delay_seconds: float,
    retry_after_seconds: float | None = None,
) -> float:
    """Exponential backoff: initial * 2**(attempt-1), capped.

    A provider ``Retry-After`` hint wins when present, also capped at
    the configured maximum so external hints cannot stall the queue.
    """
    if retry_after_seconds is not None:
        return min(max(0.0, retry_after_seconds), max_delay_seconds)
    exponent = max(0, attempt_count - 1)
    return min(max_delay_seconds, initial_delay_seconds * (2.0**exponent))


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    poll_interval_seconds: float = 2.0
    batch_size: int = 10
    concurrency: int = 5
    max_attempts: int = 5
    initial_retry_delay_seconds: float = 5.0
    max_retry_delay_seconds: float = 300.0
    stale_timeout_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.max_retry_delay_seconds < self.initial_retry_delay_seconds:
            raise ValueError("max_retry_delay_seconds must be >= initial_retry_delay_seconds")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

    @classmethod
    def from_settings(cls, settings: Settings) -> WorkerConfig:
        return cls(
            poll_interval_seconds=settings.webhook_worker_poll_interval_seconds,
            batch_size=settings.webhook_worker_batch_size,
            concurrency=settings.webhook_worker_concurrency,
            max_attempts=settings.webhook_worker_max_attempts,
            initial_retry_delay_seconds=settings.webhook_worker_initial_retry_delay_seconds,
            max_retry_delay_seconds=settings.webhook_worker_max_retry_delay_seconds,
            stale_timeout_seconds=settings.webhook_worker_stale_timeout_seconds,
        )


class WebhookWorker:
    """Polling worker. One instance per process; safe to run several."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        dispatcher: WebhookDispatcher,
        config: WorkerConfig | None = None,
        *,
        worker_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        publishing_service: Any | None = None,
    ) -> None:
        self._factory = session_factory
        self._dispatcher = dispatcher
        self._publishing_service = publishing_service
        self._config = config or WorkerConfig()
        self._worker_id = worker_id or (
            f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep or asyncio.sleep
        self._stop_event = asyncio.Event()
        self._semaphore = asyncio.Semaphore(self._config.concurrency)

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def config(self) -> WorkerConfig:
        return self._config

    def request_stop(self) -> None:
        """Ask the loop to finish the current batch and exit."""
        self._stop_event.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    async def aclose(self) -> None:
        """Close external clients owned by the worker during shutdown."""
        if hasattr(self._dispatcher, "aclose"):
            await self._dispatcher.aclose()
        if self._publishing_service is not None and hasattr(self._publishing_service, "aclose"):
            await self._publishing_service.aclose()

    # -- one receipt ------------------------------------------------------- #

    async def _apply_outcome(
        self, session: AsyncSession, claimed: store.ClaimedReceipt, outcome: DispatchOutcome, now: datetime
    ) -> None:
        if outcome.kind == IGNORED:
            await store.mark_ignored(
                session, receipt_id=claimed.id, claimed_by=self._worker_id, now=now,
                reason=outcome.reason or "ignored",
            )
        else:
            await store.mark_completed(
                session, receipt_id=claimed.id, claimed_by=self._worker_id, now=now
            )

    async def _record_failure(
        self,
        claimed: store.ClaimedReceipt,
        error_text: str,
        *,
        permanent: bool,
        retry_after_seconds: float | None = None,
    ) -> None:
        """Record retry/failed in a fresh session and commit it."""
        now = self._clock()
        async with self._factory() as session:
            try:
                if permanent or claimed.attempt_count >= claimed.max_attempts:
                    await store.mark_failed(
                        session, receipt_id=claimed.id, claimed_by=self._worker_id,
                        now=now, error=error_text,
                    )
                else:
                    delay = compute_retry_delay_seconds(
                        claimed.attempt_count,
                        initial_delay_seconds=self._config.initial_retry_delay_seconds,
                        max_delay_seconds=self._config.max_retry_delay_seconds,
                        retry_after_seconds=retry_after_seconds,
                    )
                    await store.mark_retry(
                        session, receipt_id=claimed.id, claimed_by=self._worker_id,
                        now=now, error=error_text, delay_seconds=delay,
                    )
                await session.commit()
            except Exception as exc:  # noqa: BLE001 - isolation: logging must not kill the batch
                await session.rollback()
                logger.error(
                    "github.webhook_failure_record_failed",
                    receipt_id=str(claimed.id),
                    error_type=type(exc).__name__,
                )

    async def process_claimed(self, claimed: store.ClaimedReceipt) -> None:
        """Dispatch one claimed receipt in its own transaction.

        Business writes + outcome commit together; on any error the
        attempt rolls back and the failure is recorded in a new session.
        """
        async with self._semaphore:
            async with self._factory() as session:
                try:
                    outcome = await self._dispatcher.dispatch(session, claimed)
                    await self._apply_outcome(session, claimed, outcome, self._clock())
                    await session.commit()
                    record_webhook_receipt("completed" if outcome.kind != IGNORED else "ignored")
                    logger.info(
                        "github.webhook_processed",
                        receipt_id=str(claimed.id),
                        github_delivery_id=claimed.github_delivery_id,
                        event_type=claimed.event_type,
                        outcome=outcome.kind,
                        attempt=claimed.attempt_count,
                    )
                    return
                except BaseException:
                    await session.rollback()
                    raise

    async def _process_one(self, claimed: store.ClaimedReceipt) -> None:
        try:
            await self.process_claimed(claimed)
        except UnsupportedEventError as exc:
            await self._record_ignored(claimed, exc.reason)
        except UnknownInstallationError as exc:
            await self._record_ignored(claimed, exc.reason)
        except UnknownRepositoryError as exc:
            await self._record_ignored(claimed, exc.reason)
        except PermanentProcessingError as exc:
            logger.warning(
                "github.webhook_permanent_failure",
                receipt_id=str(claimed.id),
                event_type=claimed.event_type,
                reason=exc.reason,
            )
            await self._record_failure(claimed, store.sanitize_error(exc), permanent=True)
            record_webhook_receipt("failed")
        except TransientProcessingError as exc:
            await self._record_failure(
                claimed, store.sanitize_error(exc), permanent=False,
                retry_after_seconds=exc.retry_after_seconds,
            )
            record_webhook_receipt("retry")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolation: one bad receipt never stops the worker
            logger.error(
                "github.webhook_unexpected_failure",
                receipt_id=str(claimed.id),
                event_type=claimed.event_type,
                error_type=type(exc).__name__,
            )
            await self._record_failure(claimed, store.sanitize_error(exc), permanent=False)
            record_webhook_receipt("retry")

    async def _record_ignored(self, claimed: store.ClaimedReceipt, reason: str) -> None:
        now = self._clock()
        async with self._factory() as session:
            try:
                await store.mark_ignored(
                    session, receipt_id=claimed.id, claimed_by=self._worker_id, now=now, reason=reason
                )
                await session.commit()
                logger.info(
                    "github.webhook_ignored",
                    receipt_id=str(claimed.id),
                    event_type=claimed.event_type,
                    reason=reason,
                )
            except Exception as exc:  # noqa: BLE001
                await session.rollback()
                logger.error(
                    "github.webhook_ignore_record_failed",
                    receipt_id=str(claimed.id),
                    error_type=type(exc).__name__,
                )

    # -- batch / loop -------------------------------------------------------- #

    async def run_once(self) -> int:
        """Claim and process one batch. Returns the number claimed."""
        now = self._clock()
        lease_expires = now + timedelta(seconds=self._config.stale_timeout_seconds)
        async with self._factory() as session:
            claim_session = session
            rows = await store.claim_batch(
                claim_session,
                now=now,
                limit=self._config.batch_size,
                claimed_by=self._worker_id,
                lease_expires_at=lease_expires,
                max_attempts=self._config.max_attempts,
            )
            if not rows:
                claimed = []
            else:
                claimed = [
                    store.ClaimedReceipt(
                        id=r.id,
                        github_delivery_id=r.github_delivery_id,
                        event_type=r.event_type,
                        payload=dict(r.payload or {}),
                        github_installation_id=r.github_installation_id,
                        attempt_count=r.attempt_count,
                        max_attempts=r.max_attempts,
                    )
                    for r in rows
                ]
                # Commit the claim BEFORE processing: no lock during GitHub calls.
                await claim_session.commit()

        if claimed:
            await asyncio.gather(*(self._process_one(c) for c in claimed))
        if self._publishing_service is not None:
            try:
                await self._publishing_service.run_once(
                    worker_id=self._worker_id, limit=self._config.batch_size
                )
            except Exception as exc:  # noqa: BLE001
                logger.error("github.review_publish_phase_failed", error_type=type(exc).__name__)
        return len(claimed)

    async def run_forever(self) -> None:
        """Poll until ``request_stop()``; finish the current batch first."""
        self._stop_event.clear()
        logger.info(
            "github.webhook_worker_started",
            worker_id=self._worker_id,
            batch_size=self._config.batch_size,
            concurrency=self._config.concurrency,
        )
        try:
            while not self._stop_event.is_set():
                try:
                    processed = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - a poll failure must not kill the worker
                    logger.error(
                        "github.webhook_worker_poll_failed", error_type=type(exc).__name__
                    )
                    processed = 0
                if processed:
                    continue
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._config.poll_interval_seconds
                    )
                except TimeoutError:
                    pass
        finally:
            logger.info("github.webhook_worker_stopped", worker_id=self._worker_id)


__all__ = ["WebhookWorker", "WorkerConfig", "compute_retry_delay_seconds"]
