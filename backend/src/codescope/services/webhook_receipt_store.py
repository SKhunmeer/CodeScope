"""Persistence for background webhook receipt processing (Task 3.4).

Responsibilities: claim eligible receipts under a worker lease, and apply
status transitions for claimed rows. Business dispatch lives in
``webhook_dispatcher``; the polling loop lives in ``webhook_worker``.

Claiming rules:

- Eligible: ``received``/``retry`` rows whose retry time passed (or is
  unset), plus ``processing`` rows whose lease expired (worker crash
  recovery), all below their attempt budget.
- On PostgreSQL the claim ``SELECT`` uses ``FOR UPDATE SKIP LOCKED`` so
  two workers never claim the same row, then stamps the lease. The
  worker commits the claim immediately, so no database lock is held
  while GitHub API calls run.
- On other dialects (SQLite tests) ``FOR UPDATE`` is skipped; claiming
  is then best-effort single-process only. PostgreSQL is the supported
  production claim path.
- ``attempt_count`` increments at claim time (an attempt that crashes
  still counts), and ``max_attempts`` is written from worker settings.

Status transitions are guarded by ``processing_status = 'processing'``
plus the claim owner where supplied, so a late finish from a replaced
lease holder cannot overwrite a newer attempt's outcome.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.infrastructure.database.models.github_webhook_receipt import (
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_IGNORED,
    STATUS_PROCESSING,
    STATUS_RECEIVED,
    STATUS_RETRY,
    GitHubWebhookReceipt,
)
from codescope.observability.logging import get_logger

logger = get_logger(__name__)

_MAX_ERROR_LENGTH = 1000


@dataclass(frozen=True, slots=True)
class ClaimedReceipt:
    """Snapshot of a claimed row, safe to use after the claim commit."""

    id: uuid.UUID
    github_delivery_id: str
    event_type: str
    payload: dict
    github_installation_id: int | None
    attempt_count: int
    max_attempts: int


def sanitize_error(exc: BaseException, *, fallback: str = "processing error") -> str:
    """Bounded, secret-safe error text for the ``last_error`` column.

    Typed processing errors carry a short machine-readable ``reason``;
    only that reason is stored (with the type name). For any other
    exception only the type name is stored — the raw message is never
    copied, so unexpected errors cannot leak secrets or payload data
    into the receipt row. Truncated to the column length.
    """
    reason = getattr(exc, "reason", None)
    if isinstance(reason, str) and reason.strip():
        text = f"{type(exc).__name__}: {reason.strip()}"
    else:
        text = type(exc).__name__
    if not text or text == "Exception":
        text = fallback
    return text[:_MAX_ERROR_LENGTH]


def _is_postgres(session: AsyncSession) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


async def claim_batch(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
    claimed_by: str,
    lease_expires_at: datetime,
    max_attempts: int,
) -> list[GitHubWebhookReceipt]:
    """Claim up to ``limit`` eligible receipts. Caller commits.

    Claiming stamps status=processing, lease owner/expiry, attempt
    counters, and attempt timestamps on each returned row.
    """
    pending = and_(
        GitHubWebhookReceipt.processing_status.in_([STATUS_RECEIVED, STATUS_RETRY]),
        or_(
            GitHubWebhookReceipt.next_retry_at.is_(None),
            GitHubWebhookReceipt.next_retry_at <= now,
        ),
    )
    stale = and_(
        GitHubWebhookReceipt.processing_status == STATUS_PROCESSING,
        GitHubWebhookReceipt.claim_expires_at.is_not(None),
        GitHubWebhookReceipt.claim_expires_at < now,
    )
    under_budget = GitHubWebhookReceipt.attempt_count < GitHubWebhookReceipt.max_attempts
    stmt = (
        select(GitHubWebhookReceipt)
        .where(under_budget, or_(pending, stale))
        .order_by(GitHubWebhookReceipt.created_at, GitHubWebhookReceipt.id)
        .limit(limit)
    )
    if _is_postgres(session):
        stmt = stmt.with_for_update(skip_locked=True)

    rows = list((await session.execute(stmt)).scalars().all())
    for row in rows:
        row.processing_status = STATUS_PROCESSING
        row.claimed_by = claimed_by
        row.claim_expires_at = lease_expires_at
        row.max_attempts = max_attempts
        row.attempt_count += 1
        row.processing_started_at = now
        row.last_attempt_at = now
        row.next_retry_at = None
    if rows:
        await session.flush()
        logger.info(
            "github.webhook_claimed",
            claimed_by=claimed_by,
            count=len(rows),
            postgres_skip_locked=_is_postgres(session),
        )
    return rows


async def count_stale_processing(session: AsyncSession, *, now: datetime) -> int:
    """Rows stuck in processing past their lease (recoverable on next claim)."""
    stmt = select(func.count()).select_from(GitHubWebhookReceipt).where(
        GitHubWebhookReceipt.processing_status == STATUS_PROCESSING,
        GitHubWebhookReceipt.claim_expires_at.is_not(None),
        GitHubWebhookReceipt.claim_expires_at < now,
    )
    return int((await session.execute(stmt)).scalar_one())


def _to_claimed(row: GitHubWebhookReceipt) -> ClaimedReceipt:
    return ClaimedReceipt(
        id=row.id,
        github_delivery_id=row.github_delivery_id,
        event_type=row.event_type,
        payload=dict(row.payload or {}),
        github_installation_id=row.github_installation_id,
        attempt_count=row.attempt_count,
        max_attempts=row.max_attempts,
    )


async def _transition(
    session: AsyncSession,
    *,
    receipt_id: uuid.UUID,
    claimed_by: str | None,
    values: dict,
) -> bool:
    """Apply a guarded status transition. Returns True when a row changed."""
    stmt = (
        update(GitHubWebhookReceipt)
        .where(
            GitHubWebhookReceipt.id == receipt_id,
            GitHubWebhookReceipt.processing_status == STATUS_PROCESSING,
        )
        .values(**values)
        .execution_options(synchronize_session="fetch")
    )
    if claimed_by is not None:
        stmt = stmt.where(GitHubWebhookReceipt.claimed_by == claimed_by)
    result = await session.execute(stmt)
    await session.flush()
    return (result.rowcount or 0) > 0


async def mark_completed(
    session: AsyncSession, *, receipt_id: uuid.UUID, claimed_by: str | None, now: datetime
) -> bool:
    """Caller commits."""
    return await _transition(
        session,
        receipt_id=receipt_id,
        claimed_by=claimed_by,
        values={
            "processing_status": STATUS_COMPLETED,
            "completed_at": now,
            "next_retry_at": None,
            "claim_expires_at": None,
            "last_error": None,
        },
    )


async def mark_ignored(
    session: AsyncSession,
    *,
    receipt_id: uuid.UUID,
    claimed_by: str | None,
    now: datetime,
    reason: str,
) -> bool:
    """Terminal: never retried. ``reason`` is a short machine-readable tag."""
    return await _transition(
        session,
        receipt_id=receipt_id,
        claimed_by=claimed_by,
        values={
            "processing_status": STATUS_IGNORED,
            "completed_at": now,
            "next_retry_at": None,
            "claim_expires_at": None,
            "last_error": reason[:_MAX_ERROR_LENGTH],
        },
    )


async def mark_failed(
    session: AsyncSession,
    *,
    receipt_id: uuid.UUID,
    claimed_by: str | None,
    now: datetime,
    error: str,
) -> bool:
    return await _transition(
        session,
        receipt_id=receipt_id,
        claimed_by=claimed_by,
        values={
            "processing_status": STATUS_FAILED,
            "completed_at": now,
            "next_retry_at": None,
            "claim_expires_at": None,
            "last_error": error[:_MAX_ERROR_LENGTH],
        },
    )


async def mark_retry(
    session: AsyncSession,
    *,
    receipt_id: uuid.UUID,
    claimed_by: str | None,
    now: datetime,
    error: str,
    delay_seconds: float,
) -> bool:
    return await _transition(
        session,
        receipt_id=receipt_id,
        claimed_by=claimed_by,
        values={
            "processing_status": STATUS_RETRY,
            "next_retry_at": now + timedelta(seconds=max(0.0, delay_seconds)),
            "claim_expires_at": None,
            "last_error": error[:_MAX_ERROR_LENGTH],
        },
    )


__all__ = [
    "ClaimedReceipt",
    "claim_batch",
    "count_stale_processing",
    "mark_completed",
    "mark_failed",
    "mark_ignored",
    "mark_retry",
    "sanitize_error",
]
