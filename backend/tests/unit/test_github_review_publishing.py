"""Unit tests for Task 5 GitHub review publishing.

GitHub is fully mocked (fake client). No real publishing in tests.
SQLite is used for mapping/summary/service state tests; PostgreSQL
locking tests live in the integration module.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pytest import fixture

from codescope.integrations.github.api_client import (
    GitHubPullRequestData,
    GitHubReviewData,
    GitHubReviewCommentData,
)
from codescope.integrations.github_app.errors import (
    GitHubAuthError,
    GitHubRateLimitError,
    GitHubTransientError,
    GitHubValidationError,
)
from codescope.services.github_review_diff import FilePatch, map_findings
from codescope.services.github_review_publishing import (
    PullRequestReviewPublishingService,
    ensure_publication,
)
from codescope.services.github_review_summary import (
    build_review_summary,
    escape_md,
    finding_comment_body,
    review_marker,
)

PATCH = """@@ -1,3 +1,4 @@
 context()
-old_line()
+new_line()
+another()
 tail()
"""  # right lines: 1 ctx, 2 new, 3 another, 4 tail ; left line 2 deleted


def _finding(fid, filename="app.py", line_start=2, line_end=2, severity="high", title="Bad thing"):
    return SimpleNamespace(
        id=uuid.UUID(int=fid) if isinstance(fid, int) else fid,
        filename=filename,
        line_start=line_start,
        line_end=line_end,
        severity=severity,
        title=title,
        explanation="Because reasons.",
        suggested_fix="Do better.",
        category="logic",
        evidence=None,
        confidence=80,
    )


class TestDiffMapping:
    def test_added_line_maps_right(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        result = map_findings([_finding(1, line_start=2)], files, max_inline=10)
        assert result.inline[0].line == 2
        assert result.inline[0].side == "RIGHT"
        assert result.fallback == []

    def test_context_line_maps_right(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        result = map_findings([_finding(1, line_start=1)], files, max_inline=10)
        assert result.inline[0].side == "RIGHT"

    def test_deleted_line_maps_left_when_no_right_match(self):
        patch = """@@ -5,2 +5,1 @@
 keep()
-gone()
"""
        files = {"app.py": FilePatch("app.py", "modified", patch, False)}
        # line 6 exists only on the left side
        result = map_findings([_finding(1, line_start=6)], files, max_inline=10)
        assert result.inline[0].line == 6
        assert result.inline[0].side == "LEFT"

    def test_line_not_in_diff_falls_back(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        result = map_findings([_finding(1, line_start=999)], files, max_inline=10)
        assert result.inline == []
        assert result.fallback[0].reason == "line_not_in_diff"

    def test_unknown_file_falls_back(self):
        result = map_findings([_finding(1, filename="nope.py")], {}, max_inline=10)
        assert result.fallback[0].reason == "unknown_file"

    def test_patch_missing_falls_back(self):
        files = {"app.py": FilePatch("app.py", "modified", None, True)}
        result = map_findings([_finding(1)], files, max_inline=10)
        assert result.fallback[0].reason == "patch_missing"

    def test_removed_file_falls_back(self):
        files = {"app.py": FilePatch("app.py", "removed", None, False)}
        result = map_findings([_finding(1)], files, max_inline=10)
        assert result.fallback[0].reason == "file_removed"

    def test_no_line_falls_back(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        result = map_findings([_finding(1, line_start=None, line_end=None)], files, max_inline=10)
        assert result.fallback[0].reason == "no_line_in_finding"

    def test_renamed_file_uses_current_name(self):
        files = {"new.py": FilePatch("new.py", "renamed", PATCH, False, previous_filename="old.py")}
        result = map_findings([_finding(1, filename="old.py")], files, max_inline=10)
        assert result.inline[0].path == "new.py"

    def test_cap_sends_excess_to_fallback(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        findings = [_finding(i, line_start=2) for i in range(1, 6)]
        result = map_findings(findings, files, max_inline=2)
        assert len(result.inline) == 2
        assert len(result.fallback) == 3
        assert all(f.reason == "over_comment_cap" for f in result.fallback)

    def test_range_maps_first_mappable_line(self):
        files = {"app.py": FilePatch("app.py", "modified", PATCH, False)}
        result = map_findings([_finding(1, line_start=3, line_end=4)], files, max_inline=10)
        assert result.inline[0].line == 3


class TestSummaryAndEscape:
    def test_escape_strips_forged_marker(self):
        out = escape_md("x <!-- codescope-review:fake --> y")
        assert "codescope-review:fake" not in out

    def test_escape_neutralizes_heading(self):
        out = escape_md("# Evil heading")
        assert out.startswith("\\#") or "\\#" in out

    def test_summary_has_marker_and_sha(self):
        review = SimpleNamespace(reviewed_commit_sha="abc123", summary="Looks ok")
        fid = uuid.UUID(int=7)
        findings = [_finding(fid)]
        body = build_review_summary(
            review=review,
            findings=findings,
            fallback_ids={str(fid): "line_not_in_diff"},
            inline_finding_ids=set(),
            files_reviewed_names=["app.py"],
            files_skipped_names=[],
            sync_state="complete",
            marker_review_id=fid,
            max_chars=60000,
        )
        assert review_marker(fid) in body
        assert "abc123" in body
        assert "informational" in body

    def test_summary_truncation_keeps_marker(self):
        review = SimpleNamespace(reviewed_commit_sha="x" * 10, summary="y" * 5000)
        fid = uuid.UUID(int=9)
        body = build_review_summary(
            review=review,
            findings=[],
            fallback_ids={},
            inline_finding_ids=set(),
            files_reviewed_names=[],
            files_skipped_names=[],
            sync_state="complete",
            marker_review_id=fid,
            max_chars=1200,
        )
        assert len(body) <= 1200
        assert review_marker(fid) in body

    def test_finding_comment_body(self):
        body = finding_comment_body(_finding(1, severity="critical"))
        assert "[CRITICAL]" in body
        assert "Do better." in body


# --------------------------------------------------------------------- #
# Service tests with a fake client + SQLite
# --------------------------------------------------------------------- #


class FakeTokenService:
    def __init__(self):
        self._settings = SimpleNamespace(github_api_base_url="https://api.github.com", github_api_version="2022-11-28")

    async def get_installation_access_token(self, github_installation_id):
        return SimpleNamespace(token="fake-token")


class FakeGitHubClient:
    def __init__(self, *, live_head="abc123", live_state="open", create_error=None, existing_reviews=None):
        self.live_head = live_head
        self.live_state = live_state
        self.create_error = create_error
        self.existing_reviews = existing_reviews or []
        self.create_calls = 0
        self.last_payload = None

    async def get_pull_request(self, full_name, number):
        return GitHubPullRequestData(
            github_pr_id="PR_fake",
            github_pr_number=number,
            title="T",
            state=self.live_state,
            merged=False,
            draft=False,
            head_ref="feat",
            head_sha=self.live_head,
            base_ref="main",
            base_sha="base",
        )

    async def create_pull_request_review(self, full_name, number, *, commit_id, body, event="COMMENT", comments=None):
        self.create_calls += 1
        self.last_payload = {"commit_id": commit_id, "body": body, "event": event, "comments": comments, "full_name": full_name, "number": number}
        if self.create_error is not None:
            raise self.create_error
        return GitHubReviewData(github_review_id=55501, html_url="https://github.com/o/r/pull/3#pullrequestreview-55501", body=body, commit_id=commit_id, state="COMMENTED")

    async def list_pull_request_reviews(self, full_name, number):
        return self.existing_reviews

    async def list_pull_request_comments(self, full_name, number):
        return []

    async def aclose(self):
        return None


@pytest.fixture()
async def seeded():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from codescope.infrastructure.database.models import Base
    from tests.unit.test_pull_request_reviews import _seed

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        org, repo, pr = await _seed(session, sync_state="complete", head_sha="abc123")
        result = {"factory": factory, "org_id": org.id, "repo_id": repo.id, "pr_id": pr.id, "install_row_id": repo.github_installation_id}
    yield result
    await engine.dispose()


async def _seed_review_and_publication(factory, seeded, *, files, findings_spec, reviewed_sha="abc123"):
    from codescope.infrastructure.database.models import (
        PullRequestFile,
        PullRequestReview,
        ReviewFinding,
    )

    async with factory() as session:
        review = PullRequestReview(
            pull_request_id=seeded["pr_id"],
            organization_id=seeded["org_id"],
            reviewed_commit_sha=reviewed_sha,
            provider_name="fake",
            model_name="fake-1",
            prompt_version="v1",
            review_status="completed",
            summary="Review summary text.",
            finding_count=len(findings_spec),
            files_reviewed=len(files),
            files_skipped=0,
            attempt_count=1,
            failure_reason=None,
            raw_output={},
            reviewed_at=datetime.now(UTC),
        )
        session.add(review)
        await session.flush()
        for f in files:
            session.add(
                PullRequestFile(
                    pull_request_id=seeded["pr_id"],
                    organization_id=seeded["org_id"],
                    filename=f["filename"],
                    status=f.get("status", "modified"),
                    patch=f.get("patch", PATCH),
                    patch_missing=f.get("patch_missing", False),
                    previous_filename=f.get("previous_filename"),
                    additions=1,
                    deletions=1,
                    changes=2,
                    blob_sha="blob",
                    commit_sha=reviewed_sha,
                    synced_at=datetime.now(UTC),
                )
            )
        await session.flush()
        created_findings = []
        for spec in findings_spec:
            finding = ReviewFinding(
                review_id=review.id,
                pull_request_id=seeded["pr_id"],
                organization_id=seeded["org_id"],
                repository_id=seeded["repo_id"],
                reviewed_commit_sha=reviewed_sha,
                filename=spec.get("filename", "app.py"),
                line_start=spec.get("line_start", 2),
                line_end=spec.get("line_end", spec.get("line_start", 2)),
                severity=spec.get("severity", "high"),
                category="logic",
                title=spec.get("title", "Bad thing"),
                explanation="Because reasons.",
                evidence=None,
                suggested_fix="Do better.",
                confidence=80,
                finding_status="open",
            )
            session.add(finding)
            created_findings.append(finding)
        await session.flush()
        pub = await ensure_publication(session, review=review, max_attempts=3)
        await session.commit()
        return review.id, pub.id, [f.id for f in created_findings]


def _service(factory, client, **kwargs):
    kwargs.setdefault("initial_retry_delay_seconds", 0.0)
    kwargs.setdefault("max_retry_delay_seconds", 10.0)
    kwargs.setdefault("lease_seconds", 300.0)
    return PullRequestReviewPublishingService(
        FakeTokenService(), factory, client_factory=lambda token: client, **kwargs
    )


class TestPublishingService:
    @pytest.mark.asyncio
    async def test_happy_path_publishes_inline_and_summary(self, seeded):
        factory = seeded["factory"]
        review_id, pub_id, finding_ids = await _seed_review_and_publication(
            factory, seeded,
            files=[{"filename": "app.py"}],
            findings_spec=[{"line_start": 2}, {"line_start": 999}],
        )
        client = FakeGitHubClient()
        svc = _service(factory, client)
        claimed = await svc.claim_batch(worker_id="w1", limit=10)
        assert pub_id in claimed
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status in ("published", "partially_published")
        assert client.create_calls == 1
        payload = client.last_payload
        assert payload["event"] == "COMMENT"
        assert payload["commit_id"] == "abc123"
        assert review_marker(review_id) in payload["body"]
        assert len(payload["comments"] or []) == 1

        from codescope.infrastructure.database.models import PullRequestReviewPublication, ReviewFinding
        from sqlalchemy import select

        async with factory() as session:
            pub = await session.get(PullRequestReviewPublication, pub_id)
            assert pub.github_review_id == 55501
            assert pub.publication_status == "partially_published"
            findings = list((await session.execute(select(ReviewFinding).where(ReviewFinding.review_id == review_id))).scalars().all())
            by_line = {f.line_start: f for f in findings}
            assert by_line[2].inline_status == "published_inline"
            assert by_line[999].inline_status == "summary_only"
            assert by_line[999].inline_reason == "line_not_in_diff"

    @pytest.mark.asyncio
    async def test_never_approves(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{"severity": "critical"}]
        )
        client = FakeGitHubClient()
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        await svc.publish_one(pub_id, worker_id="w1")
        assert client.last_payload["event"] == "COMMENT"

    @pytest.mark.asyncio
    async def test_stale_head_superseded_no_post(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(live_head="different999")
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "superseded"
        assert client.create_calls == 0

    @pytest.mark.asyncio
    async def test_closed_pr_fails_no_post(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(live_state="closed")
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "failed"
        assert client.create_calls == 0

    @pytest.mark.asyncio
    async def test_validation_error_retries_summary_only_once(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(create_error=GitHubValidationError("bad position"))
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "retry"
        # Second attempt: summary-only. Swap error away, expect success, no comments.
        client.create_error = None
        claimed = await svc.claim_batch(worker_id="w1", limit=10)
        assert pub_id in claimed
        status2 = await svc.publish_one(pub_id, worker_id="w1")
        assert status2 in ("published", "partially_published")
        assert not client.last_payload["comments"]

    @pytest.mark.asyncio
    async def test_transient_after_post_reconciles_without_repost(self, seeded):
        factory = seeded["factory"]
        review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(create_error=GitHubTransientError("timeout"))
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "reconciling"
        assert client.create_calls == 1
        # Next attempt: GitHub now shows the review with our marker.
        client.create_error = None
        client.existing_reviews = [
            GitHubReviewData(
                github_review_id=777,
                html_url="https://github.com/o/r/pull/3#pullrequestreview-777",
                body=f"stem {review_marker(review_id)}",
                commit_id="abc123",
                state="COMMENTED",
            )
        ]
        claimed = await svc.claim_batch(worker_id="w1", limit=10)
        assert pub_id in claimed
        status2 = await svc.publish_one(pub_id, worker_id="w1")
        assert status2 in ("published", "partially_published")
        assert client.create_calls == 1  # no second POST

    @pytest.mark.asyncio
    async def test_rate_limit_schedules_retry(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(create_error=GitHubRateLimitError("limited", retry_after_seconds=42))
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "retry"

    @pytest.mark.asyncio
    async def test_auth_error_permanent(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        client = FakeGitHubClient(create_error=GitHubAuthError("bad token"))
        svc = _service(factory, client)
        await svc.claim_batch(worker_id="w1", limit=10)
        status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "failed"

    @pytest.mark.asyncio
    async def test_max_attempts_exhausted_fails(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        # max_attempts=3 from seed; drive three transient failures.
        client = FakeGitHubClient(create_error=GitHubTransientError("timeout"))
        svc = _service(factory, client)
        for _ in range(3):
            await svc.claim_batch(worker_id="w1", limit=10)
            status = await svc.publish_one(pub_id, worker_id="w1")
        assert status == "failed"
        # No further claims.
        claimed = await svc.claim_batch(worker_id="w1", limit=10)
        assert pub_id not in claimed

    @pytest.mark.asyncio
    async def test_failed_review_creates_no_publication(self, seeded):
        factory = seeded["factory"]
        from codescope.infrastructure.database.models import PullRequestReview

        async with factory() as session:
            review = PullRequestReview(
                pull_request_id=seeded["pr_id"],
                organization_id=seeded["org_id"],
                reviewed_commit_sha="failedsha1",
                provider_name="fake",
                model_name="fake-1",
                prompt_version="v1",
                review_status="failed",
                summary=None,
                finding_count=0,
                files_reviewed=0,
                files_skipped=0,
                attempt_count=1,
                failure_reason="provider_invalid_output",
                raw_output={},
                reviewed_at=datetime.now(UTC),
            )
            session.add(review)
            await session.flush()
            result = await ensure_publication(session, review=review, max_attempts=3)
            assert result is None
            await session.commit()

    @pytest.mark.asyncio
    async def test_ensure_publication_idempotent(self, seeded):
        factory = seeded["factory"]
        from codescope.infrastructure.database.models import PullRequestReview

        async with factory() as session:
            review = PullRequestReview(
                pull_request_id=seeded["pr_id"],
                organization_id=seeded["org_id"],
                reviewed_commit_sha="idemsha01",
                provider_name="fake",
                model_name="fake-1",
                prompt_version="v1",
                review_status="completed",
                summary="s",
                finding_count=0,
                files_reviewed=0,
                files_skipped=0,
                attempt_count=1,
                failure_reason=None,
                raw_output={},
                reviewed_at=datetime.now(UTC),
            )
            session.add(review)
            await session.flush()
            first = await ensure_publication(session, review=review, max_attempts=3)
            second = await ensure_publication(session, review=review, max_attempts=3)
            assert first.id == second.id
            await session.commit()

    @pytest.mark.asyncio
    async def test_expired_lease_reclaim(self, seeded):
        factory = seeded["factory"]
        _review_id, pub_id, _fids = await _seed_review_and_publication(
            factory, seeded, files=[{"filename": "app.py"}], findings_spec=[{}]
        )
        svc = _service(factory, FakeGitHubClient(), lease_seconds=60)
        claimed = await svc.claim_batch(worker_id="w1", limit=10)
        assert pub_id in claimed
        # Not yet expired: second claim gets nothing.
        claimed2 = await svc.claim_batch(worker_id="w2", limit=10)
        assert pub_id not in claimed2
        # Expire the lease manually.
        from codescope.infrastructure.database.models import PullRequestReviewPublication

        async with factory() as session:
            pub = await session.get(PullRequestReviewPublication, pub_id)
            pub.claim_expires_at = datetime.now(UTC) - timedelta(seconds=10)
            await session.commit()
        claimed3 = await svc.claim_batch(worker_id="w2", limit=10)
        assert pub_id in claimed3
