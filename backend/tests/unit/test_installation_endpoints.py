"""Installation associate/sync HTTP endpoints (fake GitHub services)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.api.app import create_app
from codescope.config import Settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import (
    Base,
    GitHubInstallation,
    Organization,
    OrganizationMembership,
    Repository,
    User,
)
from codescope.integrations.github.api_client import GitHubInstallationDetails, GitHubRepositoryData
from codescope.services.dashboard_auth import hash_password
from codescope.services.github_installations import GitHubInstallationService
from codescope.services.github_repo_sync import RepositorySyncService

pytest.importorskip("aiosqlite")

SECRET = "test-session-secret-value"
PASSWORD = "correct-horse-battery"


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


class _FakeClient:
    async def get_installation(self, github_installation_id: int) -> GitHubInstallationDetails:
        return GitHubInstallationDetails(
            github_installation_id=github_installation_id,
            account_login="acme",
            account_type="Organization",
        )

    async def list_repositories(self, github_installation_id: int) -> list[GitHubRepositoryData]:
        return [
            GitHubRepositoryData(
                github_repository_id=1001,
                name="repo",
                full_name="acme/repo",
                default_branch="main",
                is_private=False,
            )
        ]

    async def aclose(self) -> None:
        return None


class _StubTokenService:
    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        return None


def _fake_services() -> tuple[GitHubInstallationService, RepositorySyncService]:
    stub = _StubTokenService()
    install = GitHubInstallationService(stub, client_factory=lambda token: _FakeClient())  # type: ignore[arg-type]
    return install, RepositorySyncService(stub, install, client_factory=lambda token: _FakeClient())  # type: ignore[arg-type]


async def _seed_user(factory, role: str):
    async with factory() as s:
        org = Organization(name="Acme", slug=f"acme-{uuid.uuid4().hex[:6]}", status="active")
        s.add(org)
        await s.flush()
        user = User(
            email=f"{role.lower()}@example.com",
            display_name=role.title(),
            account_status="active",
            password_hash=hash_password(PASSWORD),
        )
        s.add(user)
        await s.flush()
        s.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role=role, status="active"))
        await s.commit()
        return org.id, user.email


def _client(session_factory, settings: Settings, with_fakes: bool = True) -> TestClient:
    app = create_app(settings)
    if with_fakes:
        install, sync = _fake_services()
        app.state.github_installation_service = install
        app.state.github_repository_sync_service = sync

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


def _login(client: TestClient, email: str) -> str:
    assert client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    csrf = client.cookies.get("codescope_csrf")
    assert csrf
    return csrf


async def test_owner_can_associate_and_sync(session_factory):
    org_id, email = await _seed_user(session_factory, "OWNER")
    client = _client(session_factory, _settings())
    csrf = _login(client, email)

    res = client.post(
        f"/api/v1/organizations/{org_id}/installations",
        json={"github_installation_id": 555},
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["github_installation_id"] == 555 and body["status"] == "active"

    res = client.post(
        f"/api/v1/organizations/{org_id}/installations/{body['id']}/sync",
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 200, res.text
    assert res.json()["created"] == 1

    async with session_factory() as s:
        assert (await s.execute(select(Repository))).scalar_one().full_name == "acme/repo"


async def test_member_cannot_associate_or_sync(session_factory):
    org_id, email = await _seed_user(session_factory, "MEMBER")
    client = _client(session_factory, _settings())
    csrf = _login(client, email)
    res = client.post(
        f"/api/v1/organizations/{org_id}/installations",
        json={"github_installation_id": 555},
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 403


async def test_unauthenticated_and_unconfigured(session_factory):
    org_id, email = await _seed_user(session_factory, "OWNER")
    client = _client(session_factory, _settings(), with_fakes=False)
    res = client.post(
        f"/api/v1/organizations/{org_id}/installations",
        json={"github_installation_id": 555},
    )
    assert res.status_code == 401

    csrf = _login(client, email)
    res = client.post(
        f"/api/v1/organizations/{org_id}/installations",
        json={"github_installation_id": 555},
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 503
    # Seeded installation row is absent; sync 404 path covered by owner test data? assert 404 here.
    res = client.post(
        f"/api/v1/organizations/{org_id}/installations/{uuid.uuid4()}/sync",
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 404


async def test_cross_org_sync_not_found(session_factory):
    org_id, email = await _seed_user(session_factory, "OWNER")
    async with session_factory() as s:
        other_org = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}", status="active")
        s.add(other_org)
        await s.flush()
        inst = GitHubInstallation(
            organization_id=other_org.id,
            github_installation_id=777,
            account_login="other",
            account_type="Organization",
            installation_status="active",
        )
        s.add(inst)
        await s.commit()
        other_inst_id = inst.id
    client = _client(session_factory, _settings())
    csrf = _login(client, email)
    res = client.post(
        f"/api/v1/organizations/{org_id}/installations/{other_inst_id}/sync",
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 404
