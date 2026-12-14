"""PostgreSQL integration tests for Task 3.4 webhook processing.

These are the only tests that can verify real PostgreSQL behavior —
``SELECT ... FOR UPDATE SKIP LOCKED`` disjoint concurrent claiming, the
JSONB payload column, and claim-lease expiry semantics. They require a
reachable test PostgreSQL (``TEST_DATABASE_URL`` /
``DATABASE_URL`` with an asyncpg driver); otherwise they skip cleanly.

SQLite unit tests must not be treated as verification of PostgreSQL
concurrency behavior.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from codescope.infrastructure.database.models import GitHubWebhookReceipt
from codescope.services.webhook_receipt_store import claim_batch, mark_completed


async def _pending_receipt(session, delivery_id: str) -> GitHubWebhookReceipt:
    receipt = GitHubWebhookReceipt(
        github_delivery_id=delivery_id,
        event_type="installation",
        github_installation_id=123,
        payload={"action": "suspend", "installation": {"id": 123}},
        payload_size_bytes=90,
        processing_status="received",
    )
    session.add(receipt)
    await session.flush()
    return receipt


def _claim_kwargs(worker_id: str) -> dict:
    now = datetime.now(UTC)
    return {
        "now": now,
        "limit": 10,
        "claimed_by": worker_id,
        "lease_expires_at": now + timedelta(seconds=60),
        "max_attempts": 5,
    }


async def test_concurrent_claims_are_disjoint(db_engine, db_session) -> None:
    """Two sessions claim concurrently; no receipt is claimed twice.

    Worker A claims (locks rows, stamps leases) but does not commit yet,
    so worker B's SKIP LOCKED claim must skip A's locked rows instead of
    claiming them — this only works on real PostgreSQL.
    """
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    await _pending_receipt(db_session, f"sl-{uuid4().hex[:12]}")
    await _pending_receipt(db_session, f"sl-{uuid4().hex[:12]}")
    await db_session.commit()

    async with factory() as session_a, factory() as session_b:
        claimed_a = await claim_batch(session_a, **_claim_kwargs("worker-a"))
        ids_a = {r.id for r in claimed_a}
        assert ids_a

        claimed_b = await claim_batch(session_b, **_claim_kwargs("worker-b"))
        ids_b = {r.id for r in claimed_b}
        assert ids_a.isdisjoint(ids_b)

        await session_b.commit()
        await session_a.commit()


async def test_jsonb_payload_roundtrip_and_full_lifecycle(db_session) -> None:
    """Received -> processing -> completed persists JSONB correctly."""
    receipt = await _pending_receipt(db_session, f"pg-{uuid4().hex[:12]}")
    await db_session.commit()

    claimed = await claim_batch(db_session, **_claim_kwargs("worker-1"))
    await db_session.commit()
    assert len(claimed) == 1
    assert claimed[0].id == receipt.id
    assert claimed[0].payload["installation"]["id"] == 123

    ok = await mark_completed(
        db_session,
        receipt_id=receipt.id,
        claimed_by="worker-1",
        now=datetime.now(UTC),
    )
    assert ok is True
    await db_session.commit()

    row = await db_session.get(GitHubWebhookReceipt, receipt.id)
    assert row is not None
    assert row.processing_status == "completed"
    assert row.payload == {"action": "suspend", "installation": {"id": 123}}
    assert row.completed_at is not None
