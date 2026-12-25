"""Queue operations for repository code indexing (Task 11).

``repository_indexes`` is the durable queue: one row per repository, with
status, lease, retry, and attempt fields. API endpoints and webhook handlers
only enqueue work (short transactions); the separate index worker claims and
executes it.

Enqueue rules:

- Only active repositories in the given organization can be queued.
- An active lease (``indexing`` before ``lease_expires_at``) is never
  disturbed, so a running job is not duplicated by a concurrent request.
- Requesting an index for a ready/failed/expired repository resets retries
  and marks it ``queued``. Requesting again while already ``queued`` is
  idempotent.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from codescope.infrastructure.database.models import (
    CodeChunk,
    GitHubInstallation,
    Repository,
    RepositoryIndex,
)
from codescope.infrastructure.database.models.repository_index import (
    INDEX_FAILED,
    INDEX_INDEXING,
    INDEX_QUEUED,
)
from codescope.observability.metrics import record_rag_index_submitted


class IndexQueueError(Exception):
    """Invalid enqueue request (machine-readable reason)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ClaimedIndex:
    id: uuid.UUID
    organization_id: uuid.UUID
    repository_id: uuid.UUID
    attempt_count: int
    max_attempts: int


def _is_postgres(session: AsyncSession | Session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize naive datetimes (SQLite test doubles) to UTC for comparison."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def enqueue_repository_index(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    repository_id: uuid.UUID,
    now: datetime | None = None,
) -> RepositoryIndex:
    """Queue (or refresh) the index row for one active tenant repository.

    Caller commits. Never creates a row for a repository owned by another
    organization or for an inactive repository.
    """
    timestamp = _as_utc(now) or datetime.now(UTC)
    repository = (
        await session.execute(
            select(Repository).where(
                Repository.id == repository_id,
                Repository.organization_id == organization_id,
            )
        )
    ).scalar_one_or_none()
    if repository is None:
        raise IndexQueueError("repository_not_found")
    if repository.repository_status != "active":
        raise IndexQueueError("repository_inactive")

    row = (
        await session.execute(
            select(RepositoryIndex).where(
                RepositoryIndex.organization_id == organization_id,
                RepositoryIndex.repository_id == repository_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = RepositoryIndex(
            organization_id=organization_id,
            repository_id=repository_id,
            index_status=INDEX_QUEUED,
            requested_at=timestamp,
            attempt_count=0,
            next_retry_at=None,
            last_error=None,
        )
        session.add(row)
        await session.flush()
        record_rag_index_submitted()
        return row

    lease_expires_at = _as_utc(row.lease_expires_at)
    if row.index_status == INDEX_INDEXING and (
        lease_expires_at is not None and lease_expires_at > timestamp
    ):
        # Live worker owns this row; do not enqueue a duplicate run.
        return row
    if row.index_status == INDEX_QUEUED and (
        lease_expires_at is None or lease_expires_at > timestamp
    ):
        return row

    row.index_status = INDEX_QUEUED
    row.requested_at = timestamp
    row.started_at = None
    row.finished_at = None
    row.attempt_count = 0
    row.claimed_by = None
    row.lease_expires_at = None
    row.next_retry_at = None
    row.last_error = None
    await session.flush()
    record_rag_index_submitted()
    return row


async def claim_batch(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
    claimed_by: str,
    lease_expires_at: datetime,
    max_attempts: int,
) -> list[ClaimedIndex]:
    """Claim eligible index rows and stamp lease/attempt fields.

    Caller commits before running any external calls. Rows already indexing
    with an expired lease are recoverable without a separate sweeper, exactly
    like the webhook receipt worker.
    """
    now = _as_utc(now) or datetime.now(UTC)
    ready = and_(
        RepositoryIndex.index_status == INDEX_QUEUED,
        or_(
            RepositoryIndex.next_retry_at.is_(None),
            RepositoryIndex.next_retry_at <= now,
        ),
    )
    stale = and_(
        RepositoryIndex.index_status == INDEX_INDEXING,
        RepositoryIndex.lease_expires_at.is_not(None),
        RepositoryIndex.lease_expires_at <= now,
    )
    stmt = (
        select(RepositoryIndex)
        .where(
            RepositoryIndex.attempt_count < max_attempts,
            or_(ready, stale),
        )
        .order_by(RepositoryIndex.requested_at, RepositoryIndex.id)
        .limit(max(1, limit))
    )
    if _is_postgres(session):
        stmt = stmt.with_for_update(skip_locked=True)
    rows = list((await session.execute(stmt)).scalars().all())
    for row in rows:
        row.index_status = INDEX_INDEXING
        row.claimed_by = claimed_by
        row.lease_expires_at = lease_expires_at
        row.started_at = now
        row.next_retry_at = None
        row.attempt_count += 1
    if rows:
        await session.flush()
    return [
        ClaimedIndex(
            id=row.id,
            organization_id=row.organization_id,
            repository_id=row.repository_id,
            attempt_count=row.attempt_count,
            max_attempts=max_attempts,
        )
        for row in rows
    ]


async def mark_ready(
    session: AsyncSession,
    *,
    index_id: uuid.UUID,
    claimed_by: str,
    now: datetime,
) -> bool:
    """Mark a claimed index ready. Caller commits."""
    from codescope.infrastructure.database.models.repository_index import INDEX_READY

    stmt = (
        RepositoryIndex.__table__.update()
        .where(
            RepositoryIndex.id == index_id,
            RepositoryIndex.index_status == INDEX_INDEXING,
            RepositoryIndex.claimed_by == claimed_by,
        )
        .values(
            index_status=INDEX_READY,
            finished_at=now,
            claimed_by=None,
            lease_expires_at=None,
            next_retry_at=None,
            last_error=None,
        )
    )
    result = await session.execute(stmt)
    await session.flush()
    return (result.rowcount or 0) > 0


async def mark_retry(
    session: AsyncSession,
    *,
    index_id: uuid.UUID,
    claimed_by: str,
    now: datetime,
    error: str,
    delay_seconds: float,
) -> bool:
    """Release the lease and schedule a retry. Caller commits."""
    from datetime import timedelta

    now = _as_utc(now) or datetime.now(UTC)
    stmt = (
        RepositoryIndex.__table__.update()
        .where(
            RepositoryIndex.id == index_id,
            RepositoryIndex.index_status == INDEX_INDEXING,
            RepositoryIndex.claimed_by == claimed_by,
        )
        .values(
            index_status=INDEX_QUEUED,
            finished_at=now,
            claimed_by=None,
            lease_expires_at=None,
            next_retry_at=now + timedelta(seconds=max(0.0, delay_seconds)),
            last_error=error[:255],
        )
    )
    result = await session.execute(stmt)
    await session.flush()
    return (result.rowcount or 0) > 0


async def mark_failed(
    session: AsyncSession,
    *,
    index_id: uuid.UUID,
    claimed_by: str,
    now: datetime,
    error: str,
) -> bool:
    """Mark a claimed index terminally failed. Caller commits."""
    stmt = (
        RepositoryIndex.__table__.update()
        .where(
            RepositoryIndex.id == index_id,
            RepositoryIndex.index_status == INDEX_INDEXING,
            RepositoryIndex.claimed_by == claimed_by,
        )
        .values(
            index_status=INDEX_FAILED,
            finished_at=now,
            claimed_by=None,
            lease_expires_at=None,
            next_retry_at=None,
            last_error=error[:255],
        )
    )
    result = await session.execute(stmt)
    await session.flush()
    return (result.rowcount or 0) > 0


async def purge_repository_indexes(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    repository_ids: list[uuid.UUID] | set[uuid.UUID],
) -> int:
    """Delete chunks and queue rows for inactive repositories of one tenant.

    Active repositories are never purged here (defensive check), so a stale
    call cannot wipe a valid index. Caller commits.
    """
    ids = list(repository_ids)
    if not ids:
        return 0
    inactive_ids = list(
        (
            await session.execute(
                select(Repository.id).where(
                    Repository.organization_id == organization_id,
                    Repository.id.in_(ids),
                    Repository.repository_status != "active",
                )
            )
        ).scalars().all()
    )
    if not inactive_ids:
        return 0
    await session.execute(
        delete(CodeChunk).where(
            CodeChunk.organization_id == organization_id,
            CodeChunk.repository_id.in_(inactive_ids),
        )
    )
    await session.execute(
        delete(RepositoryIndex).where(
            RepositoryIndex.organization_id == organization_id,
            RepositoryIndex.repository_id.in_(inactive_ids),
        )
    )
    await session.flush()
    return len(inactive_ids)


async def purge_installation_indexes(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    installation_row_id: uuid.UUID,
) -> int:
    """Purge chunks and queue rows when an installation is suspended/deleted.

    Defensively refuses to purge while the installation is active, so a stale
    call cannot wipe a healthy tenant index. Historical repository rows are
    left intact; only their derived RAG data is removed. Caller commits.
    """
    installation = await session.get(GitHubInstallation, installation_row_id)
    if (
        installation is None
        or installation.organization_id != organization_id
        or installation.installation_status == "active"
    ):
        return 0
    repo_ids = list(
        (
            await session.execute(
                select(Repository.id).where(
                    Repository.organization_id == organization_id,
                    Repository.github_installation_id == installation_row_id,
                )
            )
        ).scalars().all()
    )
    if not repo_ids:
        return 0
    existing = set(
        (
            await session.execute(
                select(RepositoryIndex.repository_id).where(
                    RepositoryIndex.organization_id == organization_id,
                    RepositoryIndex.repository_id.in_(repo_ids),
                )
            )
        ).scalars().all()
    ) | set(
        (
            await session.execute(
                select(CodeChunk.repository_id).where(
                    CodeChunk.organization_id == organization_id,
                    CodeChunk.repository_id.in_(repo_ids),
                )
            )
        ).scalars().all()
    )
    await session.execute(
        delete(CodeChunk).where(
            CodeChunk.organization_id == organization_id,
            CodeChunk.repository_id.in_(repo_ids),
        )
    )
    await session.execute(
        delete(RepositoryIndex).where(
            RepositoryIndex.organization_id == organization_id,
            RepositoryIndex.repository_id.in_(repo_ids),
        )
    )
    await session.flush()
    return len(existing)


__all__ = [
    "ClaimedIndex",
    "IndexQueueError",
    "claim_batch",
    "enqueue_repository_index",
    "mark_failed",
    "mark_ready",
    "mark_retry",
    "purge_installation_indexes",
    "purge_repository_indexes",
]
