"""Tests: webhook payload parsing, ingestion service, and HTTP endpoint.

The service and endpoint run against a real (SQLite) database via the
same async session/commit path the app uses. PostgreSQL coverage lives
in tests/integration/test_github_webhook_receipts.py and runs when a
database is configured.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.api.app import create_app
from codescope.api.v1.webhook_schemas import WebhookIngestRequest
from codescope.config import Settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import Base, GitHubWebhookReceipt
from codescope.integrations.github.webhook_signature import compute_signature
from codescope.services.github_webhook_errors import InvalidWebhookPayloadError
from codescope.services.github_webhook_ingestion import (
    GitHubWebhookIngestionService,
    extract_github_installation_id,
    parse_webhook_payload,
)

pytest.importorskip("aiosqlite")

SECRET = "test-webhook-secret"
PAYLOAD = {"action": "created", "installation": {"id": 123, "account": {"login": "acme"}}}
RAW = json.dumps(PAYLOAD).encode()


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        redis_url="redis://localhost:6380/0",
        environment="test",
        log_format="console",
        github_webhook_secret=SECRET,
    )
    data.update(overrides)
    return Settings(**data)


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _count(factory) -> int:
    async with factory() as session:
        result = await session.execute(select(func.count()).select_from(GitHubWebhookReceipt))
        return int(result.scalar_one())


def _client(session_factory, settings: Settings) -> TestClient:
    app = create_app(settings)

    async def override_session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_async_session] = override_session
    return TestClient(app, raise_server_exceptions=False)


def _headers(raw: bytes = RAW, delivery: str = "d-1", event: str = "installation", secret: str = SECRET):
    return {
        "X-Hub-Signature-256": compute_signature(secret, raw),
        "X-GitHub-Delivery": delivery,
        "X-GitHub-Event": event,
        "Content-Type": "application/json",
    }


# --------------------------------------------------------------------- #
# Payload parsing / installation extraction
# --------------------------------------------------------------------- #


@pytest.mark.parametrize("raw", [b"", b"not json", b"[1,2]", b'"text"', b"42", b"\xff\xfe"])
def test_parse_rejects_malformed_payloads(raw: bytes) -> None:
    with pytest.raises(InvalidWebhookPayloadError):
        parse_webhook_payload(raw)


def test_parse_accepts_object() -> None:
    assert parse_webhook_payload(RAW) == PAYLOAD


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"installation": {"id": 7}}, 7),
        ({"installation": {"id": 0}}, None),
        ({"installation": {"id": -3}}, None),
        ({"installation": {"id": True}}, None),
        ({"installation": {"id": "7"}}, None),
        ({"installation": "x"}, None),
        ({}, None),
    ],
)
def test_extract_installation_id(payload, expected) -> None:
    assert extract_github_installation_id(payload) == expected


# --------------------------------------------------------------------- #
# Ingestion service (direct)
# --------------------------------------------------------------------- #


async def test_service_stores_then_duplicate_returns_existing(session_factory) -> None:
    service = GitHubWebhookIngestionService()
    request = WebhookIngestRequest(
        delivery_id="d-1",
        event_type="installation",
        payload=PAYLOAD,
        payload_size_bytes=len(RAW),
        github_installation_id=123,
    )
    async with session_factory() as session:
        first = await service.ingest(session, request)
        await session.commit()
        assert first.created is True
        assert first.receipt.processing_status == "received"
        assert first.receipt.payload == PAYLOAD
        receipt_id = first.receipt.id

        second = await service.ingest(session, request)
        await session.commit()
        assert second.created is False
        assert second.receipt.id == receipt_id
    assert await _count(session_factory) == 1


# --------------------------------------------------------------------- #
# HTTP endpoint
# --------------------------------------------------------------------- #


def test_http_success_stores_receipt(session_factory) -> None:
    client = _client(session_factory, _settings())
    res = client.post("/webhooks/github", content=RAW, headers=_headers())
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["duplicate"] is False
    assert body["github_delivery_id"] == "d-1"
    assert body["event_type"] == "installation"
    assert body["processing_status"] == "received"
    assert body["receipt_id"]


async def test_http_success_row_is_committed(session_factory) -> None:
    client = _client(session_factory, _settings())
    res = client.post("/webhooks/github", content=RAW, headers=_headers(delivery="d-commit"))
    assert res.status_code == 202
    assert await _count(session_factory) == 1
    async with session_factory() as session:
        row = (await session.execute(select(GitHubWebhookReceipt))).scalar_one()
        assert row.github_delivery_id == "d-commit"
        assert row.github_installation_id == 123
        assert row.payload_size_bytes == len(RAW)
        assert row.payload["installation"]["account"]["login"] == "acme"


def test_http_duplicate_delivery_is_idempotent(session_factory) -> None:
    client = _client(session_factory, _settings())
    first = client.post("/webhooks/github", content=RAW, headers=_headers())
    second = client.post("/webhooks/github", content=RAW, headers=_headers())
    assert first.status_code == 202
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["receipt_id"] == first.json()["receipt_id"]


async def test_http_duplicate_stores_single_row(session_factory) -> None:
    client = _client(session_factory, _settings())
    client.post("/webhooks/github", content=RAW, headers=_headers())
    client.post("/webhooks/github", content=RAW, headers=_headers())
    assert await _count(session_factory) == 1


@pytest.mark.parametrize(
    "headers",
    [
        # bad signature (signed with wrong secret)
        _headers(secret="wrong-secret"),
        # signature for a different body
        {**_headers(), "X-Hub-Signature-256": compute_signature(SECRET, b"{}")},
        # malformed signature header
        {**_headers(), "X-Hub-Signature-256": "sha256=nope"},
    ],
)
def test_http_invalid_signature_401_and_nothing_stored(session_factory, headers) -> None:
    client = _client(session_factory, _settings())
    res = client.post("/webhooks/github", content=RAW, headers=headers)
    assert res.status_code == 401, res.text
    assert SECRET not in res.text


async def test_http_missing_signature_401(session_factory) -> None:
    client = _client(session_factory, _settings())
    headers = _headers()
    del headers["X-Hub-Signature-256"]
    res = client.post("/webhooks/github", content=RAW, headers=headers)
    assert res.status_code == 401
    assert await _count(session_factory) == 0


async def test_http_bad_signature_stores_nothing(session_factory) -> None:
    client = _client(session_factory, _settings())
    client.post("/webhooks/github", content=RAW, headers=_headers(secret="nope"))
    assert await _count(session_factory) == 0


@pytest.mark.parametrize("raw", [b"not json", b"[1,2]", b""])
async def test_http_malformed_payload_400_and_nothing_stored(session_factory, raw: bytes) -> None:
    client = _client(session_factory, _settings())
    res = client.post("/webhooks/github", content=raw, headers=_headers(raw=raw))
    assert res.status_code == 400, res.text
    assert await _count(session_factory) == 0


@pytest.mark.parametrize("drop", ["X-GitHub-Delivery", "X-GitHub-Event"])
async def test_http_missing_delivery_headers_400(session_factory, drop: str) -> None:
    client = _client(session_factory, _settings())
    headers = _headers()
    del headers[drop]
    res = client.post("/webhooks/github", content=RAW, headers=headers)
    assert res.status_code == 400, res.text
    assert await _count(session_factory) == 0


async def test_http_missing_secret_config_500(session_factory) -> None:
    client = _client(session_factory, _settings(github_webhook_secret=None))
    res = client.post("/webhooks/github", content=RAW, headers=_headers())
    assert res.status_code == 500
    assert await _count(session_factory) == 0


async def test_http_oversize_body_413(session_factory) -> None:
    client = _client(session_factory, _settings(github_webhook_max_body_bytes=16))
    # Even a correctly signed oversize body is rejected before verification storage.
    res = client.post("/webhooks/github", content=RAW, headers=_headers())
    assert res.status_code == 413, res.text
    assert await _count(session_factory) == 0


def test_http_signature_checked_before_payload_validation(session_factory) -> None:
    # Malformed JSON + bad signature -> 401 (signature wins; body never parsed/stored).
    client = _client(session_factory, _settings())
    res = client.post(
        "/webhooks/github",
        content=b"not json",
        headers=_headers(raw=b"not json", secret="wrong-secret"),
    )
    assert res.status_code == 401
