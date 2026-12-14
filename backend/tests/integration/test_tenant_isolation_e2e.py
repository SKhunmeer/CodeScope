"""Task 6: cross-tenant DB constraints on real PostgreSQL.

Composite foreign keys must reject a PR, review, finding, or
publication that links rows from different organizations. These tests
skip when no test database is configured (never a false pass).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestReviewPublication,
    Repository,
    ReviewFinding,
)

pytestmark = pytest.mark.integration


async def _pair(session):
    """Two orgs, each with installation, repo, and PR. Returns ids."""
    out = {}
    for slug in ("alpha", "beta"):
        org = Organization(name=slug, slug=f"{slug}-{uuid.uuid4().hex[:8]}", status="active")
        session.add(org)
        await session.flush()
        inst = GitHubInstallation(
            organization_id=org.id,
            github_installation_id=8000 + uuid.uuid4().int % 100000,
            account_login=slug,
            account_type="Organization",
            installation_status="active",
        )
        session.add(inst)
        await session.flush()
        repo = Repository(
            organization_id=org.id,
            github_installation_id=inst.id,
            github_repository_id=2000 + uuid.uuid4().int % 100000,
            name="repo",
            full_name=f"{slug}/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        session.add(repo)
        await session.flush()
        pr = PullRequest(
            organization_id=org.id,
            repository_id=repo.id,
            github_pr_id=f"PR_{uuid.uuid4().hex}",
            github_pr_number=1,
            title="t",
            state="open",
            merged=False,
            draft=False,
            head_branch="feat",
            base_branch="main",
            head_sha="abc123",
        )
        session.add(pr)
        await session.flush()
        out[slug] = {"org": org.id, "repo": repo.id, "pr": pr.id}
    return out


async def test_cross_tenant_pr_rejected(db_session):
    ids = await _pair(db_session)
    await db_session.commit()
    # Beta's repo under Alpha's org.
    bad = PullRequest(
        organization_id=ids["alpha"]["org"],
        repository_id=ids["beta"]["repo"],
        github_pr_id=f"PR_{uuid.uuid4().hex}",
        github_pr_number=9,
        title="x",
        state="open",
        merged=False,
        draft=False,
        head_branch="feat",
        base_branch="main",
        head_sha="abc123",
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_cross_tenant_review_finding_publication_rejected(db_session):
    ids = await _pair(db_session)
    await db_session.commit()
    now = datetime.now(UTC)
    # Review for Alpha's PR stamped with Beta's org.
    review = PullRequestReview(
        pull_request_id=ids["alpha"]["pr"],
        organization_id=ids["beta"]["org"],
        reviewed_commit_sha="abc123",
        provider_name="fake",
        model_name="m",
        prompt_version="v1",
        review_status="completed",
        summary="s",
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output={},
        reviewed_at=now,
    )
    with pytest.raises(IntegrityError):
        db_session.add(review)
        await db_session.flush()
    await db_session.rollback()

    # Alpha review + finding stamped with Beta org/repo.
    review = PullRequestReview(
        pull_request_id=ids["alpha"]["pr"],
        organization_id=ids["alpha"]["org"],
        reviewed_commit_sha="abc123",
        provider_name="fake",
        model_name="m",
        prompt_version="v1",
        review_status="completed",
        summary="s",
        finding_count=1,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output={},
        reviewed_at=now,
    )
    db_session.add(review)
    await db_session.flush()
    finding = ReviewFinding(
        review_id=review.id,
        pull_request_id=ids["alpha"]["pr"],
        organization_id=ids["beta"]["org"],
        repository_id=ids["beta"]["repo"],
        reviewed_commit_sha="abc123",
        filename="a.py",
        line_start=1,
        line_end=1,
        severity="high",
        category="logic",
        title="t",
        explanation="e",
        confidence=10,
        finding_status="open",
    )
    with pytest.raises(IntegrityError):
        db_session.add(finding)
        await db_session.flush()
    await db_session.rollback()

    # Alpha file stamped with Beta org must fail too.
    finding_bad = PullRequestFile(
        pull_request_id=ids["alpha"]["pr"],
        organization_id=ids["beta"]["org"],
        filename="a.py",
        status="modified",
        additions=1,
        deletions=0,
        changes=1,
        patch="+x\n",
        patch_missing=False,
        commit_sha="abc123",
        synced_at=now,
    )
    with pytest.raises(IntegrityError):
        db_session.add(finding_bad)
        await db_session.flush()
    await db_session.rollback()

    # Publication: Alpha review under Beta org.
    review = PullRequestReview(
        pull_request_id=ids["alpha"]["pr"],
        organization_id=ids["alpha"]["org"],
        reviewed_commit_sha="abc123",
        provider_name="fake",
        model_name="m",
        prompt_version="v1",
        review_status="completed",
        summary="s",
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output={},
        reviewed_at=now,
    )
    db_session.add(review)
    await db_session.flush()
    pub = PullRequestReviewPublication(
        organization_id=ids["beta"]["org"],
        repository_id=ids["alpha"]["repo"],
        pull_request_id=ids["alpha"]["pr"],
        review_id=review.id,
        reviewed_commit_sha="abc123",
        publication_status="pending",
        attempt_count=0,
        max_attempts=3,
        summary_only=False,
    )
    with pytest.raises(IntegrityError):
        db_session.add(pub)
        await db_session.flush()
    await db_session.rollback()
