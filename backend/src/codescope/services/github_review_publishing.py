"""GitHub pull request review publishing service (Task 5).

Publishes persisted Task 4 AI reviews to GitHub. Hard rules:

- Intent first: a publication row exists before any GitHub call.
- No DB transaction is held open during GitHub network calls.
- One GitHub review per AI review, always event=COMMENT. Never
  approve or request changes from AI severity. Never merge.
- Never blindly re-POST after an uncertain outcome: search GitHub
  for the review marker (reconciliation) first.
- AI output never selects repo, PR, URL, or installation. All come
  from trusted DB rows. Only the existing installation client is used.
- Failure reasons stored are fixed machine codes, never GitHub
  response bodies or tokens.

Delivery is at-least-once with reconciliation, not exactly-once:
GitHub offers no idempotency key for review creation.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from codescope.infrastructure.database.models import (
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    PullRequestReviewPublication,
    Repository,
    ReviewFinding,
)
from codescope.infrastructure.database.models.pull_request import SYNC_COMPLETE
from codescope.infrastructure.database.models.pull_request_review import REVIEW_COMPLETED
from codescope.infrastructure.database.models.pull_request_review_publication import (
    PUB_FAILED,
    PUB_PARTIALLY_PUBLISHED,
    PUB_PUBLISHED,
    PUB_PUBLISHING,
    PUB_RECONCILING,
    PUB_RETRY,
    PUB_SUPERSEDED,
)
from codescope.integrations.github.api_client import (
    GitHubInstallationClient,
    GitHubReviewCommentData,
)
from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
    GitHubValidationError,
)
from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_github_review_publication
from codescope.services import tenant_repos
from codescope.services.github_review_diff import FilePatch, map_findings
from codescope.services.github_review_summary import (
    build_review_summary,
    finding_comment_body,
    review_marker,
)
from codescope.services.webhook_worker import compute_retry_delay_seconds

logger = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _is_postgres(session: AsyncSession) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


async def ensure_publication(
    session: AsyncSession,
    *,
    review: PullRequestReview,
    max_attempts: int = 5,
) -> PullRequestReviewPublication | None:
    """Create the durable intent in the caller's transaction.

    Only completed reviews publish. Returns None otherwise (for
    example failed reviews create no publication row).
    """
    if review.review_status != REVIEW_COMPLETED:
        return None
    existing = (
        await session.execute(
            select(PullRequestReviewPublication).where(
                PullRequestReviewPublication.review_id == review.id,
                PullRequestReviewPublication.organization_id == review.organization_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    pr_row = await session.get(PullRequest, review.pull_request_id)
    if pr_row is None or pr_row.organization_id != review.organization_id:
        return None
    pub = PullRequestReviewPublication(
        organization_id=review.organization_id,
        repository_id=pr_row.repository_id,
        pull_request_id=review.pull_request_id,
        review_id=review.id,
        reviewed_commit_sha=review.reviewed_commit_sha,
        publication_status="pending",
        attempt_count=0,
        max_attempts=max(1, max_attempts),
        summary_only=False,
    )
    session.add(pub)
    await session.flush()
    record_github_review_publication("created")
    return pub


class PullRequestReviewPublishingService:
    """Claim, publish, reconcile pending publication rows."""

    def __init__(
        self,
        token_service: object,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        client_factory: Callable[[str], GitHubInstallationClient] | None = None,
        clock: Callable[[], datetime] | None = None,
        max_comments_per_review: int = 100,
        max_summary_chars: int = 60000,
        max_attempts: int = 5,
        initial_retry_delay_seconds: float = 5.0,
        max_retry_delay_seconds: float = 300.0,
        lease_seconds: float = 300.0,
    ) -> None:
        self._token_service = token_service
        self._factory = session_factory
        self._client_factory = client_factory
        self._clock = clock or _now
        self._max_comments = max(1, max_comments_per_review)
        self._max_summary_chars = max(1000, min(max_summary_chars, 65000))
        self._max_attempts = max(1, max_attempts)
        self._initial_delay = initial_retry_delay_seconds
        self._max_delay = max_retry_delay_seconds
        self._lease_seconds = lease_seconds

    async def _client_for(self, github_installation_id: int) -> GitHubInstallationClient:
        access = await self._token_service.get_installation_access_token(github_installation_id)  # type: ignore[attr-defined]
        if self._client_factory is not None:
            return self._client_factory(access.token)
        settings = self._token_service._settings  # type: ignore[attr-defined]  # noqa: SLF001
        return GitHubInstallationClient(
            installation_token=access.token,
            api_base_url=settings.github_api_base_url,
            api_version=settings.github_api_version,
        )

    # -- claiming -------------------------------------------------------- #

    async def claim_batch(
        self,
        *,
        worker_id: str,
        limit: int = 10,
    ) -> list[uuid.UUID]:
        """Short transaction: claim eligible rows, commit, return ids."""
        now = self._clock()
        lease_expires = now + timedelta(seconds=self._lease_seconds)
        async with self._factory() as session:
            pending = and_(
                PullRequestReviewPublication.publication_status.in_(["pending", "retry", "reconciling"]),
                or_(
                    PullRequestReviewPublication.next_retry_at.is_(None),
                    PullRequestReviewPublication.next_retry_at <= now,
                ),
            )
            stale = and_(
                PullRequestReviewPublication.publication_status == PUB_PUBLISHING,
                PullRequestReviewPublication.claim_expires_at.is_not(None),
                PullRequestReviewPublication.claim_expires_at < now,
            )
            stmt = (
                select(PullRequestReviewPublication)
                .where(
                    PullRequestReviewPublication.attempt_count
                    < PullRequestReviewPublication.max_attempts,
                    or_(pending, stale),
                )
                .order_by(
                    PullRequestReviewPublication.created_at,
                    PullRequestReviewPublication.id,
                )
                .limit(limit)
            )
            if _is_postgres(session):
                stmt = stmt.with_for_update(skip_locked=True)
            rows = list((await session.execute(stmt)).scalars().all())
            ids: list[uuid.UUID] = []
            for row in rows:
                was_reconciling = row.publication_status == PUB_RECONCILING
                row.publication_status = PUB_PUBLISHING
                row.claimed_by = worker_id
                row.claim_expires_at = lease_expires
                row.attempt_count += 1
                row.last_attempt_at = now
                row.next_retry_at = None
                # Stale publishing rows may have an uncertain POST;
                # treat them as reconciling on the next attempt.
                if was_reconciling or row.attempt_count > 1:
                    row.failure_reason = row.failure_reason or "reconciling"
                ids.append(row.id)
            await session.commit()
            return ids

    # -- one publication --------------------------------------------------- #

    async def publish_one(self, publication_id: uuid.UUID, *, worker_id: str) -> str:
        """Publish one claimed row. Returns the final status string."""
        now = self._clock()
        # Load without holding a transaction during network calls: read
        # the small snapshot, commit/close, then work from plain data.
        snapshot = await self._load_snapshot(publication_id)
        if snapshot is None:
            return PUB_FAILED
        (
            pub_id,
            review_id,
            org_id,
            repo_row_id,
            pr_row_id,
            reviewed_sha,
            attempt_count,
            summary_only,
            prior_reason,
        ) = snapshot

        async with self._factory() as session:
            review = await session.get(PullRequestReview, review_id)
            pr = await session.get(PullRequest, pr_row_id)
            repo = await session.get(Repository, repo_row_id)
            if review is None or pr is None or repo is None:
                await self._fail(session, pub_id, worker_id, "not_found")
                await session.commit()
                return PUB_FAILED
            # Tenant re-validation from trusted rows only.
            if (
                review.organization_id != org_id
                or pr.organization_id != org_id
                or repo.organization_id != org_id
                or review.pull_request_id != pr_row_id
                or pr.repository_id != repo_row_id
                or review.reviewed_commit_sha != reviewed_sha
            ):
                await self._fail(session, pub_id, worker_id, "tenant_mismatch")
                await session.commit()
                return PUB_FAILED
            if review.review_status != REVIEW_COMPLETED:
                await self._fail(session, pub_id, worker_id, "review_not_completed")
                await session.commit()
                return PUB_FAILED
            # Superseded: a newer completed review for this PR exists.
            newer = (
                await session.execute(
                    select(PullRequestReview.id)
                    .where(
                        PullRequestReview.pull_request_id == pr_row_id,
                        PullRequestReview.review_status == REVIEW_COMPLETED,
                        PullRequestReview.reviewed_at > review.reviewed_at,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if newer is not None:
                await self._finish(
                    session, pub_id, worker_id, PUB_SUPERSEDED, reason="superseded_by_newer_review"
                )
                await session.commit()
                record_github_review_publication("superseded")
                return PUB_SUPERSEDED
            # Stale DB head: reviewed commit is no longer the PR head.
            if pr.head_sha != reviewed_sha:
                await self._finish(
                    session, pub_id, worker_id, PUB_SUPERSEDED, reason="stale_head_sha"
                )
                await session.commit()
                record_github_review_publication("superseded")
                return PUB_SUPERSEDED

            findings = list(
                (
                    await session.execute(
                        select(ReviewFinding)
                        .where(ReviewFinding.review_id == review_id)
                        .order_by(ReviewFinding.created_at, ReviewFinding.id)
                    )
                ).scalars().all()
            )
            files = list(
                (
                    await session.execute(
                        select(PullRequestFile).where(
                            PullRequestFile.pull_request_id == pr_row_id,
                            PullRequestFile.organization_id == org_id,
                        )
                    )
                ).scalars().all()
            )
            # Repository.github_installation_id is the installation row
            # UUID in this schema. Resolve the trusted row by that id.
            from codescope.infrastructure.database.models.github_installation import GitHubInstallation as _GHInst

            installation = await session.get(_GHInst, repo.github_installation_id)
            if installation is None or installation.organization_id != org_id:
                await self._fail(session, pub_id, worker_id, "installation_not_found")
                await session.commit()
                return PUB_FAILED
            if getattr(installation, "installation_status", "active") != "active":
                await self._fail(session, pub_id, worker_id, "installation_inactive")
                await session.commit()
                return PUB_FAILED

            # Snapshot plain data for the network phase. Detached ORM
            # objects must not be read after this session closes.
            from types import SimpleNamespace as _NS

            finding_data = [
                _NS(
                    id=f.id,
                    filename=f.filename,
                    line_start=f.line_start,
                    line_end=f.line_end,
                    severity=f.severity,
                    title=f.title,
                    explanation=f.explanation,
                    suggested_fix=f.suggested_fix,
                    category=f.category,
                )
                for f in findings
            ]
            file_data = [
                _NS(
                    filename=f.filename,
                    status=f.status,
                    patch=f.patch,
                    patch_missing=bool(f.patch_missing),
                    previous_filename=f.previous_filename,
                )
                for f in files
            ]
            review_data = _NS(reviewed_commit_sha=review.reviewed_commit_sha, summary=review.summary)
            repo_full_name = repo.full_name
            pr_number = int(pr.github_pr_number)
            inst_github_id = int(installation.github_installation_id)
            sync_state = pr.files_sync_state
            await session.rollback()

        needs_reconcile = prior_reason == "reconciling" or attempt_count > 1
        files_by_name = {
            f.filename: FilePatch(
                filename=f.filename,
                status=f.status,
                patch=f.patch,
                patch_missing=bool(f.patch_missing),
                previous_filename=f.previous_filename,
            )
            for f in file_data
        }
        if summary_only:
            mapping = None
            inline_comments: list[GitHubReviewCommentData] = []
            fallback_map: dict[str, str] = {str(f.id): "summary_only_retry" for f in finding_data}
        else:
            mapping = map_findings(
                finding_data, files_by_name, max_inline=self._max_comments
            )
            fallback_map = {fb.finding_id: fb.reason for fb in mapping.fallback}
            by_id = {str(f.id): f for f in finding_data}
            inline_comments = [
                GitHubReviewCommentData(
                    path=m.path,
                    line=m.line,
                    side=m.side,
                    body=finding_comment_body(by_id[m.finding_id]),
                )
                for m in mapping.inline
                if m.finding_id in by_id
            ]

        inline_ids = (
            {m.finding_id for m in mapping.inline} if mapping is not None else set()
        )
        files_reviewed = [f.filename for f in file_data if not f.patch_missing]
        files_skipped = [f.filename for f in file_data if f.patch_missing]
        summary = build_review_summary(
            review=review_data,
            findings=finding_data,
            fallback_ids=fallback_map,
            inline_finding_ids=inline_ids,
            files_reviewed_names=files_reviewed,
            files_skipped_names=files_skipped,
            sync_state=sync_state,
            marker_review_id=review_id,
            max_chars=self._max_summary_chars,
        )

        client = await self._client_for(inst_github_id)
        try:
            # Live head check before any POST.
            live_pr = await client.get_pull_request(repo_full_name, pr_number)
            if live_pr.state != "open":
                async with self._factory() as session:
                    await self._fail(session, pub_id, worker_id, "pr_closed")
                    await session.commit()
                record_github_review_publication("failed")
                return PUB_FAILED
            if live_pr.head_sha != reviewed_sha:
                async with self._factory() as session:
                    await self._finish(
                        session, pub_id, worker_id, PUB_SUPERSEDED, reason="stale_head_sha_live"
                    )
                    await session.commit()
                record_github_review_publication("superseded")
                return PUB_SUPERSEDED

            if needs_reconcile:
                found = await self._find_existing_review(client, repo_full_name, pr_number, review_id)
                if found is not None:
                    async with self._factory() as session:
                        await self._persist_success(
                            session,
                            pub_id,
                            worker_id,
                            github_review_id=found.github_review_id,
                            github_review_url=found.html_url,
                            inline_ids=inline_ids,
                            fallback_map=fallback_map,
                            reconciled=True,
                        )
                        await session.commit()
                    record_github_review_publication("reconciled")
                    return await self._final_status(pub_id)
                # Not found on GitHub. A prior POST may still be in
                # flight or just accepted but not yet visible. Do not
                # blindly POST again when the prior outcome is
                # uncertain (transient/timeout after POST): reschedule
                # for a later reconciliation pass. This closes the
                # duplicate window after lease expiry or timeout.
                # Certain failures (422 validation, 429 rate limit)
                # mean GitHub created nothing, so a retry POST is safe.
                # Everything else after attempt 1 (timeout after POST,
                # crash mid-POST, lease expiry) is uncertain: never
                # blindly POST again; reschedule reconciliation.
                if prior_reason not in (
                    "github_rate_limited",
                    "github_validation_failed_retry_summary_only",
                ):
                    return await self._schedule_retry(
                        pub_id, worker_id, "reconciling", reconciling=True
                    )

            try:
                created = await client.create_pull_request_review(
                    repo_full_name,
                    pr_number,
                    commit_id=reviewed_sha,
                    body=summary,
                    event="COMMENT",
                    comments=inline_comments or None,
                )
            except GitHubValidationError:
                if summary_only:
                    async with self._factory() as session:
                        await self._fail(session, pub_id, worker_id, "github_validation_failed")
                        await session.commit()
                    record_github_review_publication("failed")
                    return PUB_FAILED
                # One bounded summary-only retry.
                async with self._factory() as session:
                    pub = await session.get(PullRequestReviewPublication, pub_id)
                    if pub is not None and pub.claimed_by == worker_id:
                        pub.summary_only = True
                        pub.publication_status = PUB_RETRY
                        pub.next_retry_at = self._clock()
                        pub.claimed_by = None
                        pub.claim_expires_at = None
                        pub.failure_reason = "github_validation_failed_retry_summary_only"
                    await session.commit()
                record_github_review_publication("retry")
                return PUB_RETRY
            except GitHubRateLimitError as exc:
                return await self._schedule_retry(
                    pub_id, worker_id, "github_rate_limited",
                    retry_after_seconds=exc.retry_after_seconds,
                )
            except (GitHubAuthError, GitHubAppConfigError, GitHubInstallationNotFoundError):
                async with self._factory() as session:
                    await self._fail(session, pub_id, worker_id, "github_permanent_error")
                    await session.commit()
                record_github_review_publication("failed")
                return PUB_FAILED
            except GitHubTransientError:
                # Uncertain: the POST may have succeeded. Reconcile next.
                return await self._schedule_retry(
                    pub_id, worker_id, "reconciling", reconciling=True
                )

            async with self._factory() as session:
                await self._persist_success(
                    session,
                    pub_id,
                    worker_id,
                    github_review_id=created.github_review_id,
                    github_review_url=created.html_url,
                    inline_ids=inline_ids,
                    fallback_map=fallback_map,
                    reconciled=False,
                )
                await session.commit()
            record_github_review_publication("published")
            return await self._final_status(pub_id)
        finally:
            await client.aclose()

    async def _load_snapshot(self, publication_id: uuid.UUID):
        async with self._factory() as session:
            pub = await session.get(PullRequestReviewPublication, publication_id)
            if pub is None:
                return None
            return (
                pub.id,
                pub.review_id,
                pub.organization_id,
                pub.repository_id,
                pub.pull_request_id,
                pub.reviewed_commit_sha,
                pub.attempt_count,
                bool(pub.summary_only),
                pub.failure_reason,
            )

    async def _final_status(self, publication_id: uuid.UUID) -> str:
        async with self._factory() as session:
            pub = await session.get(PullRequestReviewPublication, publication_id)
            return pub.publication_status if pub is not None else PUB_FAILED

    async def _find_existing_review(self, client, full_name: str, number: int, review_id):
        marker = review_marker(review_id)
        try:
            reviews = await client.list_pull_request_reviews(full_name, number)
        except Exception:  # noqa: BLE001 - reconciliation search failure: retry later
            return None
        for r in reviews:
            if marker in (r.body or ""):
                return r
        return None

    async def _finish(self, session, pub_id, worker_id, status, *, reason: str) -> None:
        pub = await session.get(PullRequestReviewPublication, pub_id)
        if pub is None or pub.claimed_by != worker_id:
            return
        pub.publication_status = status
        pub.failure_reason = reason[:255]
        pub.claimed_by = None
        pub.claim_expires_at = None
        pub.next_retry_at = None
        await session.flush()

    async def _fail(self, session, pub_id, worker_id, reason: str) -> None:
        await self._finish(session, pub_id, worker_id, PUB_FAILED, reason=reason)

    async def _schedule_retry(self, pub_id, worker_id, reason, *, retry_after_seconds=None, reconciling=False):
        now = self._clock()
        async with self._factory() as session:
            pub = await session.get(PullRequestReviewPublication, pub_id)
            if pub is None:
                return PUB_FAILED
            if pub.attempt_count >= pub.max_attempts:
                pub.publication_status = PUB_FAILED
                pub.failure_reason = reason[:255]
                record_github_review_publication("failed")
                result = PUB_FAILED
            else:
                delay = compute_retry_delay_seconds(
                    pub.attempt_count,
                    initial_delay_seconds=self._initial_delay,
                    max_delay_seconds=self._max_delay,
                    retry_after_seconds=retry_after_seconds,
                )
                pub.publication_status = PUB_RECONCILING if reconciling else PUB_RETRY
                pub.next_retry_at = now + timedelta(seconds=delay)
                pub.failure_reason = reason[:255]
                record_github_review_publication("retry")
                result = pub.publication_status
            pub.claimed_by = None
            pub.claim_expires_at = None
            await session.commit()
            return result

    async def _persist_success(self, session, pub_id, worker_id, *, github_review_id, github_review_url, inline_ids, fallback_map, reconciled):
        pub = await session.get(PullRequestReviewPublication, pub_id)
        if pub is None or pub.claimed_by != worker_id:
            return
        # Unique github_review_id guard: another row owning it means
        # this review was already recorded. Treat as done, do not fail
        # the whole transaction with an IntegrityError.
        existing = (
            await session.execute(
                select(PullRequestReviewPublication.id).where(
                    PullRequestReviewPublication.github_review_id == github_review_id,
                    PullRequestReviewPublication.id != pub_id,
                )
            )
        ).scalar_one_or_none()
        pub.github_review_id = github_review_id
        pub.github_review_url = github_review_url
        pub.published_at = self._clock()
        pub.failure_reason = None if not reconciled else "reconciled"
        pub.claimed_by = None
        pub.claim_expires_at = None
        pub.next_retry_at = None
        findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_id == pub.review_id)
                )
            ).scalars().all()
        )
        has_fallback = False
        for f in findings:
            fid = str(f.id)
            if existing is not None:
                continue
            if fid in inline_ids:
                f.inline_status = "published_inline"
                f.inline_reason = None
            elif fid in fallback_map:
                f.inline_status = "summary_only"
                f.inline_reason = fallback_map[fid][:255]
                has_fallback = True
            else:
                f.inline_status = "summary_only"
                f.inline_reason = "not_placed_inline"
                has_fallback = True
        if existing is not None:
            pub.publication_status = PUB_PUBLISHED
        elif inline_ids and has_fallback:
            pub.publication_status = PUB_PARTIALLY_PUBLISHED
        elif fallback_map and not inline_ids and findings:
            pub.publication_status = PUB_PARTIALLY_PUBLISHED
        else:
            pub.publication_status = PUB_PUBLISHED
        await session.flush()

    async def run_once(self, *, worker_id: str, limit: int = 10) -> int:
        ids = await self.claim_batch(worker_id=worker_id, limit=limit)
        for pub_id in ids:
            try:
                await self.publish_one(pub_id, worker_id=worker_id)
            except Exception as exc:  # noqa: BLE001 - one bad row never stops the batch
                logger.error(
                    "github.review_publish_unexpected_failure",
                    publication_id=str(pub_id),
                    error_type=type(exc).__name__,
                )
                try:
                    await self._schedule_retry(pub_id, worker_id, "unexpected_failure")
                except Exception:  # noqa: BLE001
                    logger.error("github.review_publish_retry_record_failed", publication_id=str(pub_id))
        return len(ids)


__all__ = ["PullRequestReviewPublishingService", "ensure_publication"]
