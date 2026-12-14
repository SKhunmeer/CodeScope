"""End-to-end tests (Task 6).

One fake GitHub client and one fake AI provider drive the whole flow:
webhook receipt -> worker -> PR sync -> file ingestion -> AI review ->
publication intent -> GitHub review. Runs on SQLite through the real
session path. PostgreSQL locking/FK behavior lives in the integration
module and is not claimed here.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.ai.providers import AIProviderTransientError, AIReviewOutput
from codescope.config import Settings
from codescope.infrastructure.database.models import (
    Base,
    GitHubWebhookReceipt,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestReviewPublication,
    ReviewFinding,
)
from codescope.integrations.github.api_client import (
    GitHubPullRequestData,
    GitHubPullRequestFileData,
    GitHubPullRequestFilesResult,
    GitHubReviewData,
)
from codescope.integrations.github_app.errors import GitHubTransientError
from codescope.services.github_review_publishing import PullRequestReviewPublishingService
from codescope.services.github_review_summary import review_marker
from codescope.services.pull_request_reviews import PullRequestReviewService
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_worker import WebhookWorker, WorkerConfig
from tests.unit.test_pull_request_webhooks import (
    GID,
   PR_NUMBER,
    StubTokenService,
    _pr_payload,
    _receipt,
    _setup,
)

pytest.importorskip("aiosqlite")

PATCH = "@@ -1,2 +1,2 @@\n context\n-old\n+new\n tail\n"


class FakeProvider:
    provider_name = "fake"
    model_name = "fake-model"

    def __init__(self, *, error=None):
        self.error = error
        self.calls = 0

    async def complete_review(self, *, system_prompt, user_prompt):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return AIReviewOutput(
            text=json.dumps({
                "summary": "One issue.",
                "findings": [{
                    "filename": "src/app.py", "line_start": 2, "line_end": 2,
                    "severity": "high", "category": "logic", "title": "Bad line",
                    "explanation": "This looks wrong.", "evidence": "+new",
                    "suggested_fix": "Fix it.", "confidence": 90,
                }],
            }),
            provider_name=self.provider_name, model_name=self.model_name,
        )


class FakeGitHub:
    """One fake client for files sync and review publishing."""

    def __init__(self, *, head_sha="abc123", create_error=None):
        self.head_sha = head_sha
        self.create_error = create_error
        self.create_calls = 0
        self.last_payload = None
        self.existing_reviews = []

    async def get_pull_request(self, full_name, number):
        return GitHubPullRequestData(
            github_pr_id="PR_kwDO0001", github_pr_number=PR_NUMBER, title="Add feature",
            state="open", merged=False, draft=False, head_ref="feature-x",
            head_sha=self.head_sha, base_ref="main", base_sha="base0001", changed_files=1,
        )

    async def list_pull_request_files(self, full_name, number, *, expected_total=None):
        return GitHubPullRequestFilesResult(
            files=[GitHubPullRequestFileData(
                filename="src/app.py", status="modified", additions=1, deletions=1,
                changes=2, patch=PATCH,
            )],
            truncated=False, expected_total=1,
        )

    async def create_pull_request_review(self, full_name, number, *, commit_id, body, event="COMMENT", comments=None):
        self.create_calls += 1
        self.last_payload = {"commit_id": commit_id, "body": body, "event": event, "comments": comments}
        if self.create_error is not None:
            raise self.create_error
        return GitHubReviewData(
            github_review_id=424242,
            html_url=f"https://github.com/{full_name}/pull/{number}#pullrequestreview-424242",
            body=body, commit_id=commit_id, state="COMMENTED",
        )

    async def list_pull_request_reviews(self, full_name, number):
        return self.existing_reviews

    async def list_pull_request_comments(self, full_name, number):
        return []

    async def aclose(self):
        return None


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/e2e.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    yield factory
    await engine.dispose()


def _full_worker(factory, client, provider, *, publishing_enabled=True):
    dispatcher = WebhookDispatcher(
        StubTokenService(),  # type: ignore[arg-type]
        pr_review_service=PullRequestReviewService(provider) if provider is not None else None,
        publishing_enabled=publishing_enabled,
        publishing_max_attempts=3,
        client_factory=lambda token: client,
    )
    publishing = PullRequestReviewPublishingService(
        StubTokenService(), factory, client_factory=lambda token: client,
        max_attempts=3, initial_retry_delay_seconds=0.0, max_retry_delay_seconds=1.0,
    ) if publishing_enabled else None
    return WebhookWorker(factory, dispatcher, WorkerConfig(), publishing_service=publishing)


async def _all(factory, model):
    async with factory() as s:
        return list((await s.execute(select(model))).scalars().all())


class TestHappyPath:
    async def test_receipt_to_published_review(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub()
        provider = FakeProvider()
        worker = _full_worker(session_factory, client, provider)
        await _receipt(session_factory, _pr_payload("opened"))
        assert await worker.run_once() == 1

        receipt = (await _all(session_factory, GitHubWebhookReceipt))[0]
        assert receipt.processing_status == "completed"

        prs = await _all(session_factory, PullRequest)
        assert len(prs) == 1 and prs[0].files_sync_state == "complete"
        files = await _all(session_factory, PullRequestFile)
        assert len(files) == 1 and files[0].patch_missing is False

        reviews = await _all(session_factory, PullRequestReview)
        assert len(reviews) == 1
        assert reviews[0].review_status == "completed"
        assert reviews[0].reviewed_commit_sha == "abc123"
        assert reviews[0].finding_count == 1
        assert provider.calls == 1

        findings = await _all(session_factory, ReviewFinding)
        assert findings[0].inline_status == "published_inline"

        pubs = await _all(session_factory, PullRequestReviewPublication)
        assert len(pubs) == 1
        assert pubs[0].publication_status in ("published", "partially_published")
        assert pubs[0].github_review_id == 424242
        assert pubs[0].github_review_url and "424242" in pubs[0].github_review_url
        assert pubs[0].published_at is not None

        assert client.create_calls == 1
        assert client.last_payload["event"] == "COMMENT"
        assert client.last_payload["commit_id"] == "abc123"
        assert review_marker(reviews[0].id) in client.last_payload["body"]
        assert client.last_payload["comments"][0].line == 2
        assert client.last_payload["comments"][0].side == "RIGHT"

    async def test_duplicate_delivery_does_not_repost(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub()
        provider = FakeProvider()
        worker = _full_worker(session_factory, client, provider)
        delivery = uuid.uuid4().hex
        await _receipt(session_factory, _pr_payload("opened"), delivery=delivery)
        await worker.run_once()
        assert client.create_calls == 1
        # Redelivery with the same event but a fresh receipt re-runs the
        # idempotent handlers: same review, same publication, no new POST.
        await _receipt(session_factory, _pr_payload("opened"), delivery=uuid.uuid4().hex)
        await worker.run_once()
        assert provider.calls == 1
        assert client.create_calls == 1
        assert len(await _all(session_factory, PullRequestReviewPublication)) == 1


class TestFailurePaths:
    async def test_provider_failure_retries_receipt_and_publishes_nothing(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub()
        provider = FakeProvider(error=AIProviderTransientError("provider down"))
        worker = _full_worker(session_factory, client, provider)
        await _receipt(session_factory, _pr_payload("opened"))
        await worker.run_once()

        receipt = (await _all(session_factory, GitHubWebhookReceipt))[0]
        assert receipt.processing_status == "retry"
        # The whole attempt rolled back: no partial PR/files/review rows.
        assert await _all(session_factory, PullRequest) == []
        assert await _all(session_factory, PullRequestReview) == []
        assert await _all(session_factory, PullRequestReviewPublication) == []
        assert client.create_calls == 0

    async def test_publishing_disabled_creates_review_without_post(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub()
        worker = _full_worker(session_factory, client, FakeProvider(), publishing_enabled=False)
        await _receipt(session_factory, _pr_payload("opened"))
        await worker.run_once()
        assert len(await _all(session_factory, PullRequestReview)) == 1
        assert await _all(session_factory, PullRequestReviewPublication) == []
        assert client.create_calls == 0

    async def test_ai_disabled_creates_no_review_or_publication(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub()
        worker = _full_worker(session_factory, client, None)
        await _receipt(session_factory, _pr_payload("opened"))
        await worker.run_once()
        receipt = (await _all(session_factory, GitHubWebhookReceipt))[0]
        assert receipt.processing_status == "completed"
        assert await _all(session_factory, PullRequestReview) == []
        assert await _all(session_factory, PullRequestReviewPublication) == []
        assert client.create_calls == 0

    async def test_uncertain_post_reconciles_without_second_post(self, session_factory):
        await _setup(session_factory)
        client = FakeGitHub(create_error=GitHubTransientError("timeout after POST"))
        worker = _full_worker(session_factory, client, FakeProvider())
        await _receipt(session_factory, _pr_payload("opened"))
        await worker.run_once()
        pub = (await _all(session_factory, PullRequestReviewPublication))[0]
        assert pub.publication_status == "reconciling"
        assert client.create_calls == 1

        # Attempt 2: GitHub shows no review yet. Must not POST again.
        client.create_error = None
        await worker.run_once()
        pub = (await _all(session_factory, PullRequestReviewPublication))[0]
        assert pub.publication_status == "reconciling"
        assert client.create_calls == 1

        # Attempt 3: review now visible with our marker. Adopt it.
        review = (await _all(session_factory, PullRequestReview))[0]
        client.existing_reviews = [GitHubReviewData(
            github_review_id=777,
            html_url="https://github.com/acme/repo/pull/7#pullrequestreview-777",
            body=f"stem {review_marker(review.id)}", commit_id="abc123", state="COMMENTED",
        )]
        await worker.run_once()
        pub = (await _all(session_factory, PullRequestReviewPublication))[0]
        assert pub.publication_status in ("published", "partially_published")
        assert pub.github_review_id == 777
        assert client.create_calls == 1


class TestSafeDefaults:
    def test_ai_and_publishing_off_by_default(self):
        settings = Settings(
            database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
            redis_url="redis://localhost:6380/0",
            environment="test",
        )
        assert settings.ai_review_enabled is False
        assert settings.ai_provider == "none"
        assert settings.github_review_publishing_enabled is False
        assert settings.webhook_worker_enabled is False

    def test_missing_provider_fails_closed(self):
        from codescope.ai.providers import AIProviderConfigError, build_provider

        settings = Settings(
            database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
            redis_url="redis://localhost:6380/0",
            environment="test",
            ai_review_enabled=True,
        )
        with pytest.raises(AIProviderConfigError):
            build_provider(settings)
