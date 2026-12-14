"""Unit tests for PR AI review orchestration (Task 4).

Uses a fake provider and an in-memory SQLite database. No paid API.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.ai.prompts import PROMPT_VERSION
from codescope.ai.providers import (
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIReviewOutput,
)
from codescope.infrastructure.database.models import (
    Base,
    GitHubInstallation,
    Organization,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    ReviewFinding,
)
from codescope.infrastructure.database.models.repository import Repository
from codescope.services.pull_request_reviews import PullRequestReviewService
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    TransientProcessingError,
)


class FakeProvider:
    provider_name = "fake"
    model_name = "fake-model"

    def __init__(self, *, text: str | None = None, error: Exception | None = None) -> None:
        self.text = text if text is not None else json.dumps(
            {
                "summary": "One issue found.",
                "findings": [
                    {
                        "filename": "src/app.py",
                        "line_start": 1,
                        "line_end": 1,
                        "severity": "high",
                        "category": "security",
                        "title": "Injection",
                        "explanation": "Unhandled input.",
                        "evidence": "+bad()",
                        "suggested_fix": "Validate input.",
                        "confidence": 88,
                    }
                ],
            }
        )
        self.error = error
        self.calls = 0
        self.last_system: str | None = None
        self.last_user: str | None = None

    async def complete_review(self, *, system_prompt: str, user_prompt: str) -> AIReviewOutput:
        self.calls += 1
        self.last_system = system_prompt
        self.last_user = user_prompt
        if self.error is not None:
            raise self.error
        return AIReviewOutput(text=self.text, provider_name=self.provider_name, model_name=self.model_name)


async def _seed(session: AsyncSession, *, sync_state: str = "complete", head_sha: str = "a" * 40):
    org = Organization(name="Org", slug=f"org-{uuid.uuid4().hex[:8]}", status="active")
    session.add(org)
    await session.flush()
    inst = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=7000 + uuid.uuid4().int % 100000,
        account_login="acme",
        account_type="Organization",
        installation_status="active",
    )
    session.add(inst)
    await session.flush()
    repo = Repository(
        organization_id=org.id,
        github_installation_id=inst.id,
        github_repository_id=1000 + uuid.uuid4().int % 100000,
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
        github_pr_id=f"PR_{uuid.uuid4().hex}",
        github_pr_number=3,
        title="Change",
        body="body",
        state="open",
        merged=False,
        draft=False,
        head_branch="feat",
        base_branch="main",
        head_sha=head_sha,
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
        files_sync_state=sync_state,
        files_synced_at=None,
        files_synced_head_sha=head_sha if sync_state != "pending" else None,
        files_expected_total=1,
        files_stored_count=1,
    )
    session.add(pr)
    await session.flush()
    now = datetime.now(UTC)
    session.add(
        PullRequestFile(
            pull_request_id=pr.id,
            organization_id=org.id,
            filename="src/app.py",
            previous_filename=None,
            status="modified",
            additions=1,
            deletions=0,
            changes=1,
            patch="+bad()\n",
            patch_missing=False,
            blob_sha=None,
            commit_sha=head_sha,
            synced_at=now,
        )
    )
    await session.commit()
    return org, repo, pr


@pytest.fixture()
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


class TestReviewFlow:
    async def test_review_persists_findings(self, db_session):
        org, repo, pr = await _seed(db_session)
        provider = FakeProvider()
        service = PullRequestReviewService(provider)
        outcome = await service.review_pull_request(
            db_session, pull_request=pr, organization_id=org.id
        )
        await db_session.commit()
        assert outcome.already_reviewed is False
        assert outcome.review.review_status == "completed"
        assert outcome.review.finding_count == 1
        assert outcome.review.files_reviewed == 1
        assert provider.calls == 1
        assert "UNTRUSTED DATA" in (provider.last_system or "")

        findings = (
            await db_session.execute(
                __import__("sqlalchemy").select(ReviewFinding)
            )
        ).scalars().all()
        assert len(findings) == 1
        assert findings[0].severity == "high"
        assert findings[0].reviewed_commit_sha == "a" * 40
        assert findings[0].organization_id == org.id

    async def test_duplicate_review_skips_provider(self, db_session):
        org, repo, pr = await _seed(db_session)
        provider = FakeProvider()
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

    async def test_new_head_sha_reviews_again(self, db_session):
        org, repo, pr = await _seed(db_session)
        provider = FakeProvider()
        service = PullRequestReviewService(provider)
        await service.review_pull_request(
            db_session, pull_request=pr, organization_id=org.id
        )
        await db_session.commit()
        pr.head_sha = "c" * 40
        db_session.add(pr)
        await db_session.commit()
        outcome = await service.review_pull_request(
            db_session, pull_request=pr, organization_id=org.id
        )
        assert outcome.already_reviewed is False
        assert provider.calls == 2
        assert outcome.review.reviewed_commit_sha == "c" * 40

    async def test_pending_sync_is_transient(self, db_session):
        org, repo, pr = await _seed(db_session, sync_state="pending")
        service = PullRequestReviewService(FakeProvider())
        with pytest.raises(TransientProcessingError) as excinfo:
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=org.id
            )
        assert "files_not_synced" in str(excinfo.value)

    async def test_tenant_mismatch_is_permanent(self, db_session):
        org, repo, pr = await _seed(db_session)
        service = PullRequestReviewService(FakeProvider())
        with pytest.raises(PermanentProcessingError):
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=uuid.uuid4()
            )

    async def test_provider_transient_maps_to_transient(self, db_session):
        org, repo, pr = await _seed(db_session)
        from codescope.ai.providers import AIProviderTransientError

        service = PullRequestReviewService(
            FakeProvider(error=AIProviderTransientError("boom"))
        )
        with pytest.raises(TransientProcessingError):
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=org.id
            )
        await db_session.rollback()

    async def test_provider_rate_limit_maps_to_transient(self, db_session):
        org, repo, pr = await _seed(db_session)
        service = PullRequestReviewService(
            FakeProvider(error=AIProviderRateLimitError(retry_after_seconds=9.0))
        )
        with pytest.raises(TransientProcessingError) as excinfo:
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=org.id
            )
        assert excinfo.value.retry_after_seconds == 9.0
        await db_session.rollback()

    async def test_provider_permanent_maps_to_permanent(self, db_session):
        org, repo, pr = await _seed(db_session)
        service = PullRequestReviewService(
            FakeProvider(error=AIProviderPermanentError("auth failed"))
        )
        with pytest.raises(PermanentProcessingError):
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=org.id
            )
        await db_session.rollback()

    async def test_invalid_json_is_transient_and_persists_nothing(self, db_session):
        org, repo, pr = await _seed(db_session)
        service = PullRequestReviewService(FakeProvider(text="not json"))
        with pytest.raises(TransientProcessingError):
            await service.review_pull_request(
                db_session, pull_request=pr, organization_id=org.id
            )
        await db_session.rollback()
        count = (
            await db_session.execute(
                __import__("sqlalchemy").select(PullRequestReview)
            )
        ).scalars().all()
        assert len(count) == 0

    async def test_prompt_injection_finding_for_unreviewed_file_dropped(self, db_session):
        org, repo, pr = await _seed(db_session)
        provider = FakeProvider(
            text=json.dumps(
                {
                    "summary": "s",
                    "findings": [
                        {
                            "filename": "src/evil.py",
                            "line_start": 1,
                            "line_end": 1,
                            "severity": "critical",
                            "category": "security",
                            "title": "Pwned",
                            "explanation": "Injected.",
                            "evidence": None,
                            "suggested_fix": None,
                            "confidence": 100,
                        }
                    ],
                }
            )
        )
        service = PullRequestReviewService(provider)
        outcome = await service.review_pull_request(
            db_session, pull_request=pr, organization_id=org.id
        )
        await db_session.commit()
        assert outcome.review.finding_count == 0
        assert outcome.review.review_status == "completed"
        assert "UNTRUSTED DATA" in (provider.last_system or "")

    async def test_review_rows_carry_tenant_and_prompt_version(self, db_session):
        org, repo, pr = await _seed(db_session)
        service = PullRequestReviewService(FakeProvider())
        outcome = await service.review_pull_request(
            db_session, pull_request=pr, organization_id=org.id
        )
        await db_session.commit()
        assert outcome.review.organization_id == org.id
        assert outcome.review.pull_request_id == pr.id
        assert outcome.review.prompt_version == PROMPT_VERSION
        assert outcome.review.provider_name == "fake"
