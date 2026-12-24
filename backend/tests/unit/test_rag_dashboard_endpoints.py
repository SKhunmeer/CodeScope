"""HTTP tests for repository indexing endpoints and RAG review metadata."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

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
    PullRequest,
    PullRequestReview,
    Repository,
    RepositoryIndex,
    User,
)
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


class _StubTokenService:
    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        return None


def _client(session_factory, settings: Settings, with_fakes: bool = True) -> TestClient:
    app = create_app(settings)
    if with_fakes:
        stub = _StubTokenService()
        install = GitHubInstallationService(stub)
        app.state.github_installation_service = install
        app.state.github_repository_sync_service = RepositorySyncService(stub, install)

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
    res = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    csrf = client.cookies.get("codescope_csrf")
    assert csrf
    return csrf


async def _seed(factory, role: str = "OWNER", *, rag_enabled: bool = True):
    async with factory() as session:
        org = Organization(name="Acme", slug=f"acme-{uuid.uuid4().hex[:6]}", status="active")
        other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}", status="active")
        session.add_all([org, other])
        await session.flush()
        user = User(
            email=f"{role.lower()}-{uuid.uuid4().hex[:6]}@example.com",
            display_name=role.title(),
            account_status="active",
            password_hash=hash_password(PASSWORD),
        )
        session.add(user)
        await session.flush()
        session.add(
            OrganizationMembership(
                organization_id=org.id, user_id=user.id, role=role, status="active"
            )
        )
        inst = GitHubInstallation(
            organization_id=org.id,
            github_installation_id=1000 + uuid.uuid4().int % 10000,
            account_login="acme",
            account_type="Organization",
            installation_status="active",
        )
        other_inst = GitHubInstallation(
            organization_id=other.id,
            github_installation_id=1000 + uuid.uuid4().int % 10000,
            account_login="other",
            account_type="Organization",
            installation_status="active",
        )
        session.add_all([inst, other_inst])
        await session.flush()
        repo = Repository(
            organization_id=org.id,
            github_installation_id=inst.id,
            github_repository_id=1,
            name="repo",
            full_name="acme/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        other_repo = Repository(
            organization_id=other.id,
            github_installation_id=other_inst.id,
            github_repository_id=2,
            name="repo",
            full_name="other/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        session.add_all([repo, other_repo])
        await session.flush()
        pr = PullRequest(
            organization_id=org.id,
            repository_id=repo.id,
            github_pr_id=f"PR_{uuid.uuid4().hex}",
            github_pr_number=7,
            title="Feature",
            body=None,
            state="open",
            merged=False,
            draft=False,
            head_branch="feat",
            base_branch="main",
            head_sha="a" * 40,
            base_sha="b" * 40,
            author_login="dev",
            author_github_id=1,
            html_url=None,
            payload=None,
            last_delivery_id=None,
            github_created_at=None,
            files_sync_state="complete",
            files_stored_count=0,
            files_expected_total=0,
        )
        session.add(pr)
        await session.flush()
        review = PullRequestReview(
            organization_id=org.id,
            pull_request_id=pr.id,
            reviewed_commit_sha=pr.head_sha,
            review_status="completed",
            provider_name="fake",
            model_name="fake-model",
            prompt_version="v2",
            summary="ok",
            finding_count=0,
            files_reviewed=0,
            files_skipped=0,
            attempt_count=1,
            rag_enabled=True,
            rag_chunk_count=1,
            rag_sources=[{"file_path": "src/a.py", "similarity": 0.9}],
            reviewed_at=datetime.now(UTC),
        )
        session.add(review)
        await session.commit()
        return org.id, user.email, repo.id, other_repo.id, pr.id, review.id


def _rag_settings(**overrides) -> Settings:
    return _settings(
        rag_enabled=True,
        ai_embedding_model="text-embedding-3-small",
        ai_embedding_api_key="test-key",
        **overrides,
    )


async def test_owner_triggers_and_reads_index_status(session_factory):
    org_id, email, repo_id, other_repo_id, _, _ = await _seed(session_factory)
    client = _client(session_factory, _rag_settings())
    csrf = _login(client, email)

    empty = client.get(f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index")
    assert empty.status_code == 200
    assert empty.json() == {"rag_enabled": True, "repository_id": str(repo_id), "status": None, "index": None}

    res = client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "queued"
    assert body["index"]["attempt_count"] == 0

    # Repeated trigger is idempotent while queued.
    again = client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": csrf},
    )
    assert again.status_code == 200
    assert again.json()["index"]["id"] == body["index"]["id"]

    status = client.get(f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index")
    assert status.json()["status"] == "queued"
    assert status.json()["index"]["requested_at"] is not None

    # Repository list includes index status and chunk count.
    repos = client.get(f"/api/v1/organizations/{org_id}/repositories")
    assert repos.status_code == 200
    assert repos.json()["items"][0]["index_status"] == "queued"
    assert repos.json()["items"][0]["index_chunk_count"] == 0

    # Cross-tenant repository cannot be read or queued via this org.
    assert client.get(f"/api/v1/organizations/{org_id}/repositories/{other_repo_id}/index").status_code == 404
    assert client.post(
        f"/api/v1/organizations/{org_id}/repositories/{other_repo_id}/index",
        headers={"x-csrf-token": csrf},
    ).status_code == 404


async def test_index_trigger_permissions_csrf_and_rag_disabled(session_factory):
    org_id, owner_email, repo_id, _, _, _ = await _seed(session_factory)
    # Member of the same organization cannot trigger indexing.
    async with session_factory() as session:
        member = User(
            email=f"member-{uuid.uuid4().hex[:6]}@example.com",
            display_name="Member",
            account_status="active",
            password_hash=hash_password(PASSWORD),
        )
        session.add(member)
        await session.flush()
        session.add(
            OrganizationMembership(
                organization_id=org_id, user_id=member.id, role="MEMBER", status="active"
            )
        )
        await session.commit()
        member_email = member.email
    member_client = _client(session_factory, _rag_settings())
    member_csrf = _login(member_client, member_email)
    res = member_client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": member_csrf},
    )
    assert res.status_code == 403

    owner_client = _client(session_factory, _rag_settings())
    owner_csrf = _login(owner_client, owner_email)
    assert owner_client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index"
    ).status_code == 403

    disabled_client = _client(session_factory, _settings(rag_enabled=False))
    disabled_csrf = _login(disabled_client, owner_email)
    assert disabled_client.get(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index"
    ).json()["rag_enabled"] is False
    assert disabled_client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": disabled_csrf},
    ).status_code == 503

    # Inactive repository returns 404.
    async with session_factory() as session:
        row = await session.get(Repository, repo_id)
        row.repository_status = "inactive"
        await session.commit()
    assert owner_client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": owner_csrf},
    ).status_code == 404


async def test_live_lease_is_not_disturbed_by_trigger(session_factory):
    org_id, email, repo_id, _, _, _ = await _seed(session_factory)
    client = _client(session_factory, _rag_settings())
    csrf = _login(client, email)
    assert client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": csrf},
    ).status_code == 200

    async with session_factory() as session:
        row = (await session.execute(select(RepositoryIndex))).scalar_one()
        row.index_status = "indexing"
        row.claimed_by = "worker-1"
        row.lease_expires_at = datetime.now(UTC) + timedelta(seconds=300)
        row.attempt_count = 1
        await session.commit()

    assert client.post(
        f"/api/v1/organizations/{org_id}/repositories/{repo_id}/index",
        headers={"x-csrf-token": csrf},
    ).status_code == 200
    async with session_factory() as session:
        row = (await session.execute(select(RepositoryIndex))).scalar_one()
        assert row.index_status == "indexing" and row.claimed_by == "worker-1"
        assert row.attempt_count == 1


async def test_review_detail_includes_rag_metadata(session_factory):
    org_id, email, _, _, _, review_id = await _seed(session_factory)
    client = _client(session_factory, _rag_settings())
    _login(client, email)
    res = client.get(f"/api/v1/organizations/{org_id}/reviews/{review_id}")
    assert res.status_code == 200
    review = res.json()["review"]
    assert review["rag_enabled"] is True
    assert review["rag_chunk_count"] == 1
    assert review["rag_sources"] == [{"file_path": "src/a.py", "similarity": 0.9}]


async def test_production_settings_require_embedding_config():
    base = dict(
        database_url="postgresql+asyncpg://codescope:strongpass@postgres:5432/codescope",
        redis_url="redis://:strongredispass@redis:6379/0",
        environment="production",
        log_format="json",
        trusted_hosts="api.example.com",
        cors_allow_origins="https://app.example.com",
        dashboard_session_secret="a-long-random-production-secret",
    )
    with pytest.raises(ValueError, match="AI_EMBEDDING_MODEL"):
        Settings(**base, rag_enabled=True, ai_api_key="test-key")
    with pytest.raises(ValueError, match="AI_API_KEY or AI_EMBEDDING_API_KEY"):
        Settings(**base, rag_enabled=True, ai_embedding_model="text-embedding-3-small")
    with pytest.raises(ValueError, match="LANGSMITH_API_KEY"):
        Settings(**base, langsmith_tracing=True)
    settings = Settings(
        **base,
        rag_enabled=True,
        ai_embedding_model="text-embedding-3-small",
        ai_embedding_api_key="test-key",
        langsmith_tracing=True,
        langsmith_api_key="test-langsmith-key",
    )
    assert settings.rag_enabled and settings.langsmith_tracing
