"""Live PostgreSQL tests for AI review persistence (Task 4).

Uses TEST_DATABASE_URL / DATABASE_URL against real PostgreSQL only.
A fake provider stands in for the LLM, so no paid API is required.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.ai.providers import AIReviewOutput
from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    ReviewFinding,
)
from codescope.infrastructure.database.models.pull_request_review import (
    ALL_SEVERITIES,
    FINDING_OPEN,
)
from codescope.infrastructure.database.models.repository import Repository
from codescope.services.pull_request_reviews import PullRequestReviewService


class FakeLiveProvider:
    provider_name = "fake-live"
    model_name = "fake-live-model"

    def __init__(self) -> None:
        self.calls = 0

    async def complete_review(self, *, system_prompt: str, user_prompt: str) -> AIReviewOutput:
        self.calls += 1
        return AIReviewOutput(
            text=json.dumps(
                {
                    "summary": "Live review summary.",
                    "findings": [
                        {
                            "filename": "src/live.py",
                            "line_start": 2,
                            "line_end": 3,
                            "severity": "medium",
                            "category": "logic",
                            "title": "Off by one",
                            "explanation": "Loop bound excludes the last item.",
                            "evidence": "+for i in range(len(items)-1):",
                            "suggested_fix": "Use range(len(items)).",
                            "confidence": 75,
                        }
                    ],
                }
            ),
            provider_name=self.provider_name,
            model_name=self.model_name,
        )


async def _seed_pr(session: AsyncSession, *, head_sha: str = "d" * 40):
    org = Organization(name="LiveOrg", slug=f"live-{uuid.uuid4().hex[:10]}")
    session.add(org)
    await session.flush()
    inst = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=8000 + uuid.uuid4().int % 100000,
        account_login="acme",
        account_type="Organization",
        installation_status="active",
    )
    session.add(inst)
    await session.flush()
    repo = Repository(
        organization_id=org.id,
        github_installation_id=inst.id,
        github_repository_id=900000 + uuid.uuid4().int % 90000,
        name="live-repo",
        full_name=f"o/live-{uuid.uuid4().hex[:6]}",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    session.add(repo)
    await session.flush()
    pr = PullRequest(
        organization_id=org.id,
        repository_id=repo.id,
        github_pr_id=f"PR_LIVE_{uuid.uuid4().hex}",
        github_pr_number=11,
        title="Live PR",
        body="body",
        state="open",
        merged=False,
        draft=False,
        head_branch="feat",
        base_branch="main",
        head_sha=head_sha,
        base_sha="e" * 40,
        author_login="dev",
        author_github_id=42,
        html_url=None,
        payload=None,
        last_delivery_id=None,
        github_created_at=None,
        github_updated_at=None,
        github_closed_at=None,
        github_merged_at=None,
        files_sync_state="complete",
        files_synced_at=datetime.now(UTC),
        files_synced_head_sha=head_sha,
        files_expected_total=1,
        files_stored_count=1,
    )
    session.add(pr)
    await session.flush()
    session.add(
        PullRequestFile(
            pull_request_id=pr.id,
            organization_id=org.id,
            filename="src/live.py",
            previous_filename=None,
            status="modified",
            additions=3,
            deletions=1,
            changes=4,
            patch="+for i in range(len(items)-1):\n",
            patch_missing=False,
            blob_sha=None,
            commit_sha=head_sha,
            synced_at=datetime.now(UTC),
        )
    )
    await session.commit()
    return org, repo, pr


@pytest.mark.integration
async def test_live_review_persists(db_session: AsyncSession):
    org, repo, pr = await _seed_pr(db_session)
    provider = FakeLiveProvider()
    service = PullRequestReviewService(provider)
    outcome = await service.review_pull_request(
        db_session, pull_request=pr, organization_id=org.id
    )
    await db_session.commit()
    assert outcome.review.review_status == "completed"
    assert outcome.review.finding_count == 1
    assert outcome.review.organization_id == org.id
    assert outcome.review.provider_name == "fake-live"
    assert provider.calls == 1

    findings = (
        await db_session.execute(
            select(ReviewFinding).where(ReviewFinding.review_id == outcome.review.id)
        )
    ).scalars().all()
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity == "medium"
    assert finding.category == "logic"
    assert finding.filename == "src/live.py"
    assert finding.line_start == 2
    assert finding.line_end == 3
    assert finding.finding_status == FINDING_OPEN
    assert finding.organization_id == org.id
    assert finding.pull_request_id == pr.id
    assert finding.repository_id == repo.id


@pytest.mark.integration
async def test_live_duplicate_review_prevented(db_session: AsyncSession):
    org, repo, pr = await _seed_pr(db_session)
    provider = FakeLiveProvider()
    service = PullRequestReviewService(provider)
    first = await service.review_pull_request(
        db_session, pull_request=pr, organization_id=org.id
    )
    await db_session.commit()
    second = await service.review_pull_request(
        db_session, pull_request=pr, organization_id=org.id
    )
    assert second.already_reviewed is True
    assert second.review.id == first.review.id
    assert provider.calls == 1


@pytest.mark.integration
async def test_live_review_unique_constraint(db_session: AsyncSession):
    org, repo, pr = await _seed_pr(db_session)
    provider = FakeLiveProvider()
    service = PullRequestReviewService(provider)
    outcome = await service.review_pull_request(
        db_session, pull_request=pr, organization_id=org.id
    )
    await db_session.commit()
    dup = PullRequestReview(
        pull_request_id=pr.id,
        organization_id=org.id,
        reviewed_commit_sha=outcome.review.reviewed_commit_sha,
        provider_name="other",
        model_name="other-model",
        prompt_version=outcome.review.prompt_version,
        review_status="completed",
        summary=None,
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output=None,
        reviewed_at=datetime.now(UTC),
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.integration
async def test_live_finding_severity_constraint(db_session: AsyncSession):
    org, repo, pr = await _seed_pr(db_session)
    review = PullRequestReview(
        pull_request_id=pr.id,
        organization_id=org.id,
        reviewed_commit_sha="d" * 40,
        provider_name="fake",
        model_name="m",
        prompt_version="v1",
        review_status="completed",
        summary=None,
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output=None,
        reviewed_at=datetime.now(UTC),
    )
    db_session.add(review)
    await db_session.flush()
    bad = ReviewFinding(
        review_id=review.id,
        pull_request_id=pr.id,
        organization_id=org.id,
        repository_id=repo.id,
        reviewed_commit_sha="d" * 40,
        filename="src/live.py",
        line_start=1,
        line_end=1,
        severity="severe",
        category="logic",
        title="t",
        explanation="e",
        evidence=None,
        suggested_fix=None,
        confidence=10,
        finding_status="open",
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
    assert set(ALL_SEVERITIES) == {"critical", "high", "medium", "low", "info"}


@pytest.mark.integration
async def test_live_finding_tenant_fk(db_session: AsyncSession):
    org, repo, pr = await _seed_pr(db_session)
    other_org = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:10]}")
    db_session.add(other_org)
    await db_session.flush()
    review = PullRequestReview(
        pull_request_id=pr.id,
        organization_id=org.id,
        reviewed_commit_sha="d" * 40,
        provider_name="fake",
        model_name="m",
        prompt_version="v1",
        review_status="completed",
        summary=None,
        finding_count=0,
        files_reviewed=1,
        files_skipped=0,
        attempt_count=1,
        failure_reason=None,
        raw_output=None,
        reviewed_at=datetime.now(UTC),
    )
    db_session.add(review)
    await db_session.flush()
    bad = ReviewFinding(
        review_id=review.id,
        pull_request_id=pr.id,
        organization_id=other_org.id,
        repository_id=repo.id,
        reviewed_commit_sha="d" * 40,
        filename="src/live.py",
        line_start=1,
        line_end=1,
        severity="low",
        category="logic",
        title="t",
        explanation="e",
        evidence=None,
        suggested_fix=None,
        confidence=10,
        finding_status="open",
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()
