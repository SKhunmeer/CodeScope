"""PostgreSQL integration tests for Task 5 publishing claims.

Uses live PostgreSQL (TEST_DATABASE_URL). GitHub is mocked.
conftest provides db_session + db_engine (create_all/drop_all per test).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestReviewPublication,
)
from codescope.infrastructure.database.models.repository import Repository
from codescope.services.github_review_publishing import (
    PullRequestReviewPublishingService,
    ensure_publication,
)

pytestmark = pytest.mark.integration


class _FakeTokenService:
    class _settings:
        github_api_base_url = "https://api.github.com"
        github_api_version = "2022-11-28"

    async def get_installation_access_token(self, github_installation_id):
        from types import SimpleNamespace

        return SimpleNamespace(token="fake-token")


def _service(factory):
    return PullRequestReviewPublishingService(
        _FakeTokenService(),
        factory,
        client_factory=lambda token: None,
        initial_retry_delay_seconds=0.0,
        max_retry_delay_seconds=10.0,
        lease_seconds=300.0,
    )


async def _make_review(session, *, tag):
    evidence_sha = f"pgsha{tag}0001"
    org = Organization(name="Org", slug=f"org-pg-{tag}", status="active")
    session.add(org)
    await session.flush()
    inst = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=99000 + tag,
        account_login="acme",
        account_type="Organization",
        installation_status="active",
    )
    session.add(inst)
    await session.flush()
    repo = Repository(
        organization_id=org.id,
        github_installation_id=inst.id,
        github_repository_id=88000 + tag,
        name="repo",
        full_name="o/repo",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    session.add(repo)
    await session.flush()
    pr = PullRequest(
        organization_id=org.id,
        repository_id=repo.id,
        github_pr_id=f"PR_pg_{tag}",
        github_pr_number=3,
        title="Change",
        body="body",
        state="open",
        merged=False,
        draft=False,
        head_branch="feat",
        base_branch="main",
        head_sha=evidence_sha,
        base_sha="b" * 40,
        author_login="dev",
        author_github_id=1,
        html_url=None,
        payload=None,
        last_delivery_id=None,
        github_created_at=None,
        github_updated_at=None,
        github_closed_at=None,
        github_merged_at=None,
        files_sync_state="complete",
        files_synced_at=datetime.now(UTC),
        files_synced_head_sha=evidence_sha,
        files_expected_total=1,
        files_stored_count=1,
    )
    session.add(pr)
    await session.flush()
    session.add(
        PullRequestFile(
            pull_request_id=pr.id,
            organization_id=org.id,
            filename="app.py",
            previous_filename=None,
            status="modified",
            additions=1,
            deletions=0,
            changes=1,
            patch="@@ -1,1 +1,1 @@\n-old\n+new\n",
            patch_missing=False,
            blob_sha=None,
            commit_sha=evidence_sha,
            synced_at=datetime.now(UTC),
        )
    )
    review = PullRequestReview(
        pull_request_id=pr.id,
        organization_id=org.id,
        reviewed_commit_sha=evidence_sha,
        provider_name="fake",
        model_name="fake-1",
        prompt_version="v1",
        review_status="completed",
        summary="s",
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output={},
        reviewed_at=datetime.now(UTC),
    )
    session.add(review)
    await session.flush()
    pub = await ensure_publication(session, review=review, max_attempts=3)
    await session.commit()
    return {"org_id": org.id, "repo_id": repo.id, "pr_id": pr.id, "review_id": review.id, "pub_id": pub.id}


@pytest.mark.asyncio
async def test_concurrent_claims_only_one_wins(db_session, db_engine):
    """Two workers claim at once; SKIP LOCKED gives the row to one."""
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    seeded = await _make_review(db_session, tag=1)
    svc1 = _service(factory)
    svc2 = _service(factory)

    async def _claim(svc, wid):
        return await svc.claim_batch(worker_id=wid, limit=10)

    results = await asyncio.gather(_claim(svc1, "w1"), _claim(svc2, "w2"))
    claimed = [pid for batch in results for pid in batch]
    assert claimed.count(seeded["pub_id"]) == 1


@pytest.mark.asyncio
async def test_expired_lease_reclaim_pg(db_session, db_engine):
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    seeded = await _make_review(db_session, tag=2)
    svc = _service(factory)
    first = await svc.claim_batch(worker_id="w1", limit=10)
    assert seeded["pub_id"] in first
    second = await svc.claim_batch(worker_id="w2", limit=10)
    assert seeded["pub_id"] not in second

    async with factory() as session:
        pub = await session.get(PullRequestReviewPublication, seeded["pub_id"])
        pub.claim_expires_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()

    third = await svc.claim_batch(worker_id="w2", limit=10)
    assert seeded["pub_id"] in third


@pytest.mark.asyncio
async def test_tenant_fk_rejects_cross_org_publication(db_session, db_engine):
    """Composite FK blocks a publication pointing at another org's PR."""
    seeded = await _make_review(db_session, tag=3)
    other = Organization(name="Other", slug="org-pg-other3", status="active")
    db_session.add(other)
    await db_session.flush()
    bad = PullRequestReviewPublication(
        organization_id=other.id,
        repository_id=seeded["repo_id"],
        pull_request_id=seeded["pr_id"],
        review_id=seeded["review_id"],
        reviewed_commit_sha="pgsha30001",
        publication_status="pending",
        attempt_count=0,
        max_attempts=3,
        summary_only=False,
    )
    db_session.add(bad)
    with pytest.raises(Exception):
        await db_session.flush()
    await db_session.rollback()
