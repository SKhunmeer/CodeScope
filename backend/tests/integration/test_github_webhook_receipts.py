"""Integration tests: webhook receipt ingestion on real PostgreSQL.

Uses the shared ``db_session`` fixture (``Base.metadata.create_all``),
like the other integration tests. Skips cleanly when no test database
is configured. SQLite coverage of the same code paths lives in
tests/unit/test_github_webhooks.py.
"""

from __future__ import annotations

import json

from sqlalchemy import func, select

from codescope.api.v1.webhook_schemas import WebhookIngestRequest
from codescope.infrastructure.database.models import GitHubWebhookReceipt
from codescope.services.github_webhook_ingestion import GitHubWebhookIngestionService

PAYLOAD = {"action": "created", "installation": {"id": 4242}}
RAW = json.dumps(PAYLOAD).encode()


def _request(delivery_id: str = "pg-delivery-1") -> WebhookIngestRequest:
    return WebhookIngestRequest(
        delivery_id=delivery_id,
        event_type="installation",
        payload=PAYLOAD,
        payload_size_bytes=len(RAW),
        github_installation_id=4242,
    )


async def _count(db_session) -> int:
    result = await db_session.execute(
        select(func.count()).select_from(GitHubWebhookReceipt)
    )
    return int(result.scalar_one())


async def test_receipt_persists_with_jsonb_payload(db_session) -> None:
    service = GitHubWebhookIngestionService()
    result = await service.ingest(db_session, _request())
    assert result.created is True

    rows = list((await db_session.execute(select(GitHubWebhookReceipt))).scalars().all())
    assert len(rows) == 1
    assert rows[0].github_delivery_id == "pg-delivery-1"
    assert rows[0].github_installation_id == 4242
    assert rows[0].payload["installation"]["id"] == 4242
    assert rows[0].processing_status == "received"
    assert rows[0].created_at is not None


async def test_duplicate_delivery_returns_existing_row(db_session) -> None:
    service = GitHubWebhookIngestionService()
    first = await service.ingest(db_session, _request())
    second = await service.ingest(db_session, _request())
    assert first.created is True
    assert second.created is False
    assert second.receipt.id == first.receipt.id
    assert await _count(db_session) == 1


async def test_distinct_deliveries_store_distinct_rows(db_session) -> None:
    service = GitHubWebhookIngestionService()
    await service.ingest(db_session, _request("pg-delivery-1"))
    await service.ingest(db_session, _request("pg-delivery-2"))
    assert await _count(db_session) == 2
