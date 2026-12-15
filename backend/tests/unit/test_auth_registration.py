"""Registration: creates user + personal org (OWNER membership), logs in."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.api.app import create_app
from codescope.config import Settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import (
    Base,
    Organization,
    OrganizationMembership,
    User,
)

pytest.importorskip("aiosqlite")

SECRET = "test-session-secret-value"


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        redis_url="redis://localhost:6380/0",
        environment="test",
        log_format="console",
        dashboard_session_secret=SECRET,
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


async def test_register_creates_user_org_owner_and_logs_in(session_factory):
    client = _client(session_factory, _settings())
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "New@Example.com",
            "password": "correct-horse-battery",
            "display_name": "New User",
            "organization_name": "New Co",
        },
    )
    assert res.status_code == 200, res.text

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "new@example.com"
    assert len(body["organizations"]) == 1
    assert body["organizations"][0]["slug"] == "new-co"

    async with session_factory() as s:
        user = (await s.execute(select(User).where(User.email == "new@example.com"))).scalar_one()
        assert user.password_hash and user.password_hash.startswith("scrypt$")
        membership = (await s.execute(select(OrganizationMembership))).scalar_one()
        assert membership.role == "OWNER"
        org = await s.get(Organization, membership.organization_id)
        assert org.slug == "new-co"


async def test_register_duplicate_email_rejected_and_login_still_works(session_factory):
    client = _client(session_factory, _settings())
    payload = {"email": "dup@example.com", "password": "correct-horse-battery"}
    assert client.post("/api/v1/auth/register", json=payload).status_code == 200
    csrf = client.cookies.get("codescope_csrf")
    assert client.post("/api/v1/auth/logout", headers={"x-csrf-token": csrf}).status_code == 200
    res = client.post("/api/v1/auth/register", json=payload, headers={"x-csrf-token": csrf})
    assert res.status_code == 409
    assert client.post("/api/v1/auth/login", json=payload).status_code == 200


async def test_register_short_password_rejected(session_factory):
    client = _client(session_factory, _settings())
    res = client.post(
        "/api/v1/auth/register",
        json={"email": "short@example.com", "password": "short"},
    )
    assert res.status_code == 422


async def test_register_fails_closed_without_secret(session_factory):
    client = _client(session_factory, _settings(dashboard_session_secret=None))
    res = client.post(
        "/api/v1/auth/register",
        json={"email": "nosecret@example.com", "password": "correct-horse-battery"},
    )
    assert res.status_code == 503
