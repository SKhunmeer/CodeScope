"""Background repository code indexing worker (Task 11).

``repository_indexes`` is the durable queue. Like the webhook worker, this
worker claims a small batch in a short transaction (committed before any
GitHub/embedding calls), processes each repository in its own transaction,
and records retries/backoff on the row itself so state survives restarts.

- Permanent errors (truncated tree, missing/inactive repository, bad
  credentials, embedding config/dimension mismatch) fail terminally.
- Transient errors (GitHub 5xx/rate limit, embedding network/429) retry
  with exponential backoff bounded by configuration and any Retry-After hint.
- Stale ``indexing`` rows whose lease expired are reclaimed automatically.
- One failed job never stops the batch.
"""

from __future__ import annotations

import asyncio
import os
import socket
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from codescope.observability.logging import get_logger
from codescope.services import repository_index_queue as queue
from codescope.services.repository_indexing import (
    IndexPermanentError,
    IndexTransientError,
    RepositoryIndexService,
)
from codescope.services.webhook_worker import compute_retry_delay_seconds

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from codescope.config import Settings

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class IndexWorkerConfig:
    poll_interval_seconds: float = 3.0
    batch_size: int = 3
    lease_seconds: float = 300.0
    max_attempts: int = 3
    initial_retry_delay_seconds: float = 5.0
    max_retry_delay_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.max_retry_delay_seconds < self.initial_retry_delay_seconds:
            raise ValueError("max_retry_delay_seconds must be >= initial_retry_delay_seconds")

    @classmethod
    def from_settings(cls, settings: Settings) -> IndexWorkerConfig:
        return cls(
            poll_interval_seconds=settings.webhook_worker_poll_interval_seconds,
            batch_size=min(3, settings.webhook_worker_batch_size),
            lease_seconds=settings.webhook_worker_stale_timeout_seconds,
            max_attempts=settings.rag_index_max_attempts,
            initial_retry_delay_seconds=settings.webhook_worker_initial_retry_delay_seconds,
            max_retry_delay_seconds=settings.webhook_worker_max_retry_delay_seconds,
        )


class RepositoryIndexWorker:
    """Polling worker for repository indexing. Safe to run several."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        index_service: RepositoryIndexService,
        config: IndexWorkerConfig | None = None,
        *,
        worker_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._factory = session_factory
        self._index_service = index_service
        self._config = config or IndexWorkerConfig()
        self._worker_id = worker_id or (
            f"index-{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep or asyncio.sleep
        self._stop_event = asyncio.Event()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def config(self) -> IndexWorkerConfig:
        return self._config

    def request_stop(self) -> None:
        self._stop_event.set()

    async def aclose(self) -> None:
        """Close external clients owned by the index service during shutdown."""
        if hasattr(self._index_service, "aclose"):
            await self._index_service.aclose()

    async def _record_failure(
        self,
        claimed: queue.ClaimedIndex,
        error: str,
        *,
        permanent: bool,
        retry_after_seconds: float | None = None,
    ) -> None:
        now = self._clock()
        async with self._factory() as session:
            try:
                if permanent or claimed.attempt_count >= claimed.max_attempts:
                    await queue.mark_failed(
                        session,
                        index_id=claimed.id,
                        claimed_by=self._worker_id,
                        now=now,
                        error=error,
                    )
                else:
                    delay = compute_retry_delay_seconds(
                        claimed.attempt_count,
                        initial_delay_seconds=self._config.initial_retry_delay_seconds,
                        max_delay_seconds=self._config.max_retry_delay_seconds,
                        retry_after_seconds=retry_after_seconds,
                    )
                    await queue.mark_retry(
                        session,
                        index_id=claimed.id,
                        claimed_by=self._worker_id,
                        now=now,
                        error=error,
                        delay_seconds=delay,
                    )
                await session.commit()
            except Exception as exc:  # noqa: BLE001 - isolation: logging must not kill the batch
                await session.rollback()
                logger.error(
                    "rag.index_failure_record_failed",
                    index_id=str(claimed.id),
                    error_type=type(exc).__name__,
                )

    async def process_claimed(self, claimed: queue.ClaimedIndex) -> None:
        """Run one claimed index job in its own transaction. Caller owns retries."""
        async with self._factory() as session:
            try:
                await self._index_service.index_repository(
                    session,
                    organization_id=claimed.organization_id,
                    repository_id=claimed.repository_id,
                )
                await queue.mark_ready(
                    session,
                    index_id=claimed.id,
                    claimed_by=self._worker_id,
                    now=self._clock(),
                )
                await session.commit()
                logger.info(
                    "rag.index_job_completed",
                    index_id=str(claimed.id),
                    repository_id=str(claimed.repository_id),
                    attempt=claimed.attempt_count,
                )
            except BaseException:
                await session.rollback()
                raise

    async def _process_one(self, claimed: queue.ClaimedIndex) -> None:
        try:
            await self.process_claimed(claimed)
        except IndexPermanentError as exc:
            logger.warning(
                "rag.index_job_permanent_failure",
                index_id=str(claimed.id),
                reason=exc.reason,
            )
            await self._record_failure(claimed, exc.reason, permanent=True)
        except IndexTransientError as exc:
            await self._record_failure(
                claimed,
                exc.reason,
                permanent=False,
                retry_after_seconds=exc.retry_after_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolation
            logger.error(
                "rag.index_job_unexpected_failure",
                index_id=str(claimed.id),
                error_type=type(exc).__name__,
            )
            await self._record_failure(claimed, "unexpected_error", permanent=False)

    async def run_once(self) -> int:
        """Claim and process one batch. Returns the number claimed."""
        now = self._clock()
        lease_expires = now + timedelta(seconds=self._config.lease_seconds)
        async with self._factory() as session:
            claimed = await queue.claim_batch(
                session,
                now=now,
                limit=self._config.batch_size,
                claimed_by=self._worker_id,
                lease_expires_at=lease_expires,
                max_attempts=self._config.max_attempts,
            )
            if claimed:
                await session.commit()
        if claimed:
            await asyncio.gather(*(self._process_one(item) for item in claimed))
        return len(claimed)

    async def run_forever(self) -> None:
        """Poll until ``request_stop()``; finish the current batch first."""
        self._stop_event.clear()
        logger.info(
            "rag.index_worker_started",
            worker_id=self._worker_id,
            batch_size=self._config.batch_size,
        )
        try:
            while not self._stop_event.is_set():
                try:
                    processed = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - poll must not kill the worker
                    logger.error(
                        "rag.index_worker_poll_failed", error_type=type(exc).__name__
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
            logger.info("rag.index_worker_stopped", worker_id=self._worker_id)


__all__ = ["IndexWorkerConfig", "RepositoryIndexWorker"]
