"""Task 7: dashboard auth and tenant-scoped read APIs.

SQLite through the real session path (same pattern as earlier API
tests). PostgreSQL behavior is covered by the integration suite.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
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
    PullRequestReviewPublication,
    Repository,
    ReviewFinding,
    User,
)
from codescope.services.dashboard_auth import hash_password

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


async def _seed(factory):
    async with factory() as s:
        org = Organization(name="Acme", slug=f"acme-{uuid.uuid4().hex[:6]}", status="active")
        s.add(org)
        await s.flush()
        other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}", status="active")
        s.add(other)
        user = User(
            email="dev@example.com", display_name="Dev", account_status="active",
            password_hash=hash_password(PASSWORD),
        )
        s.add(user)
        await s.flush()
        s.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role="member", status="active"))
        inst = GitHubInstallation(
            organization_id=org.id, github_installation_id=555,
            account_login="acme", account_type="Organization", installation_status="active",
        )
        s.add(inst)
        await s.flush()
        repo = Repository(
            organization_id=org.id, github_installation_id=inst.id, github_repository_id=1001,
            name="repo", full_name="acme/repo", default_branch="main", is_private=False,
            repository_status="active",
        )
        s.add(repo)
        await s.flush()
        pr = PullRequest(
            organization_id=org.id, repository_id=repo.id, github_pr_id="PR_x",
            github_pr_number=7, title="Add feature", state="open", merged=False, draft=False,
            head_branch="feat", base_branch="main", head_sha="abc123",
        )
        s.add(pr)
        await s.flush()
        review = PullRequestReview(
            pull_request_id=pr.id, organization_id=org.id, reviewed_commit_sha="abc123",
            provider_name="fake", model_name="m", prompt_version="v1",
            review_status="completed", summary="One issue.", finding_count=1,
            files_reviewed=1, files_skipped=0, attempt_count=1, raw_output={},
            reviewed_at=datetime.now(UTC),
        )
        s.add(review)
        await s.flush()
        s.add(ReviewFinding(
            review_id=review.id, pull_request_id=pr.id, organization_id=org.id,
            repository_id=repo.id, reviewed_commit_sha="abc123", filename="src/app.py",
            line_start=2, line_end=2, severity="high", category="security",
            title="Injection", explanation="Bad input.", confidence=90, finding_status="open",
        ))
        await s.flush()
        pub = PullRequestReviewPublication(
            organization_id=org.id, repository_id=repo.id, pull_request_id=pr.id,
            review_id=review.id, reviewed_commit_sha="abc123", publication_status="pending",
            attempt_count=0, max_attempts=3, summary_only=False,
        )
        s.add(pub)
        await s.commit()
        return {"org": org.id, "other": other.id, "user": user.id, "repo": repo.id, "pr": pr.id, "review": review.id}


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


async def test_login_me_and_tenant_scoping(session_factory):
    ids = await _seed(session_factory)
    client = _client(session_factory, _settings())
    res = client.get("/api/v1/auth/me")
    assert res.status_code == 401

    res = client.post("/api/v1/auth/login", json={"email": "dev@example.com", "password": "wrong"})
    assert res.status_code == 401
    assert "password" not in res.cookies.get("codescope_session", "")

    res = client.post("/api/v1/auth/login", json={"email": "dev@example.com", "password": PASSWORD})
    assert res.status_code == 200, res.text
    assert "codescope_session=" in res.headers.get("set-cookie", "")

    res = client.get("/api/v1/auth/me")
    assert res.status_code == 200
    org_ids = [o["id"] for o in res.json()["organizations"]]
    assert str(ids["org"]) in org_ids
    assert str(ids["other"]) not in org_ids

    base = f"/api/v1/organizations/{ids['org']}"
    other_base = f"/api/v1/organizations/{ids['other']}"

    res = client.get(f"{base}/overview")
    assert res.status_code == 200
    body = res.json()
    assert body["repositories"] == 1 and body["open_pull_requests"] == 1
    assert body["reviews_completed"] == 1 and body["publications_pending"] == 1

    res = client.get(f"{other_base}/overview")
    assert res.status_code == 403

    res = client.get(f"{base}/repositories")
    assert res.json()["items"][0]["full_name"] == "acme/repo"

    res = client.get(f"{base}/repositories/{ids['repo']}/pull-requests")
    assert res.json()["items"][0]["review_status"] == "completed"

    res = client.get(f"{base}/reviews/{ids['review']}")
    body = res.json()
    assert body["findings"][0]["severity"] == "high"
    assert body["publication"]["status"] == "pending"

    # Cross-tenant review id under the other org is 403 (no membership).
    res = client.get(f"{other_base}/reviews/{ids['review']}")
    assert res.status_code == 403

    # Unknown review under own org is 404.
    res = client.get(f"{base}/reviews/{uuid.uuid4()}")
    assert res.status_code == 404


async def test_login_fails_closed_without_secret(session_factory):
    await _seed(session_factory)
    client = _client(session_factory, _settings(dashboard_session_secret=None))
    res = client.post("/api/v1/auth/login", json={"email": "dev@example.com", "password": PASSWORD})
    assert res.status_code == 503
