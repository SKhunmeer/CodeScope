"""Pull request AI review orchestration (Task 4).

Flow per review request:

1. Load the PR by ID. Tenant fields come from the PR row only.
2. Duplicate guard: a completed review for the same PR, head SHA, and
   prompt version means this commit was already reviewed. Return it
   without calling the provider.
3. Verify ingestion: files must be synced (`complete`, `partial`, or
   `truncated`). `pending` means files were never fetched, so there
   is nothing honest to review yet.
4. Select reviewable files, build the safe prompt, call the provider.
5. Validate the structured output. Invalid top-level output is a
   transient provider failure (the worker retries); individual bad
   findings are dropped and counted.
6. Persist one review row plus its findings in the caller's
   transaction. The unique (PR, SHA, prompt version) key is the hard
   duplicate guard if two workers race.

The provider call happens here, inside the background worker
transaction, never inside a webhook HTTP handler. The caller commits.

Stale-result protection: the reviewed SHA is the PR head recorded at
review start. If a newer push lands mid-review, the review still
describes the SHA it analyzed, and the next synchronize event reviews
the new head. A late result can never overwrite a newer review
because identity is (PR, SHA, prompt version), not "latest".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.ai.prompts import PROMPT_VERSION, SYSTEM_PROMPT, prepare_review_prompt
from codescope.ai.providers import (
    AIProvider,
    AIProviderConfigError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
    parse_review_output,
)
from codescope.ai.validation import validate_review_output
from codescope.infrastructure.database.models import (
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    ReviewFinding,
)
from codescope.infrastructure.database.models.pull_request import SYNC_COMPLETE, SYNC_PARTIAL, SYNC_TRUNCATED
from codescope.infrastructure.database.models.pull_request_review import (
    FINDING_OPEN,
    REVIEW_COMPLETED,
)
from codescope.observability.logging import get_logger
from codescope.observability.metrics import record_ai_review
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    TransientProcessingError,
)

logger = get_logger(__name__)

REVIEWABLE_SYNC_STATES = frozenset({SYNC_COMPLETE, SYNC_PARTIAL, SYNC_TRUNCATED})

_FAILURE_REASON_MAX = 255


@dataclass(slots=True)
class ReviewOutcome:
    review: PullRequestReview
    already_reviewed: bool = False
    skipped: bool = False
    skip_reason: str = ""


class PullRequestReviewService:
    """Run one AI review for one pull request. Caller commits."""

    def __init__(
        self,
        provider: AIProvider,
        *,
        max_files: int = 50,
        max_diff_chars: int = 120_000,
        max_patch_chars_per_file: int = 20_000,
    ) -> None:
        self._provider = provider
        self._max_files = max_files
        self._max_diff_chars = max_diff_chars
        self._max_patch_chars = max_patch_chars_per_file

    async def review_pull_request(
        self,
        session: AsyncSession,
        *,
        pull_request: PullRequest,
        organization_id: uuid.UUID,
    ) -> ReviewOutcome:
        """Review one PR at its recorded head SHA. Caller commits."""
        if pull_request.organization_id != organization_id:
            raise PermanentProcessingError("pull_request_tenant_mismatch")

        reviewed_sha = pull_request.head_sha
        existing = await self._find_review(session, pull_request.id, reviewed_sha)
        if existing is not None and existing.review_status == REVIEW_COMPLETED:
            record_ai_review("already_reviewed")
            return ReviewOutcome(review=existing, already_reviewed=True)

        if pull_request.files_sync_state not in REVIEWABLE_SYNC_STATES:
            # Files were never ingested (or ingestion failed). There is
            # nothing to review yet; the next synchronize event will
            # re-trigger after ingestion completes.
            raise TransientProcessingError("files_not_synced")

        files = list(
            (
                await session.execute(
                    select(PullRequestFile)
                    .where(PullRequestFile.pull_request_id == pull_request.id)
                    .order_by(PullRequestFile.filename)
                )
            ).scalars().all()
        )
        prepared = prepare_review_prompt(
            pull_request,
            files,
            max_files=self._max_files,
            max_diff_chars=self._max_diff_chars,
            max_patch_chars_per_file=self._max_patch_chars,
        )

        try:
            output = await self._provider.complete_review(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=prepared.user_prompt,
            )
            parsed = parse_review_output(output.text)
        except AIProviderConfigError as exc:
            raise PermanentProcessingError("ai_provider_not_configured") from exc
        except AIProviderPermanentError as exc:
            raise PermanentProcessingError("ai_provider_permanent_error") from exc
        except AIProviderRateLimitError as exc:
            raise TransientProcessingError(
                "ai_provider_rate_limited", retry_after_seconds=exc.retry_after_seconds
            ) from exc
        except AIProviderTransientError as exc:
            raise TransientProcessingError("ai_provider_transient_error") from exc

        validated = validate_review_output(
            parsed, reviewed_filenames=prepared.reviewed_filenames
        )

        now = datetime.now(UTC)
        review = PullRequestReview(
            pull_request_id=pull_request.id,
            organization_id=pull_request.organization_id,
            reviewed_commit_sha=reviewed_sha,
            provider_name=self._provider.provider_name,
            model_name=self._provider.model_name,
            prompt_version=PROMPT_VERSION,
            review_status=REVIEW_COMPLETED,
            summary=validated.summary or None,
            finding_count=len(validated.findings),
            files_reviewed=prepared.files_reviewed,
            files_skipped=prepared.files_skipped,
            attempt_count=1,
            failure_reason=None,
            raw_output=parsed,
            reviewed_at=now,
        )
        try:
            session.add(review)
            await session.flush()
        except IntegrityError as exc:
            # A concurrent worker already reviewed this SHA. Roll back
            # to the savepoint and return the winner's review.
            await session.rollback()
            winner = await self._find_review(session, pull_request.id, reviewed_sha)
            if winner is not None:
                return ReviewOutcome(review=winner, already_reviewed=True)
            raise TransientProcessingError("review_conflict") from exc

        for finding in validated.findings:
            session.add(
                ReviewFinding(
                    review_id=review.id,
                    pull_request_id=pull_request.id,
                    organization_id=pull_request.organization_id,
                    repository_id=pull_request.repository_id,
                    reviewed_commit_sha=reviewed_sha,
                    filename=finding.filename,
                    line_start=finding.line_start,
                    line_end=finding.line_end,
                    severity=finding.severity,
                    category=finding.category,
                    title=finding.title,
                    explanation=finding.explanation,
                    evidence=finding.evidence,
                    suggested_fix=finding.suggested_fix,
                    confidence=finding.confidence,
                    finding_status=FINDING_OPEN,
                )
            )
        await session.flush()

        record_ai_review("completed")
        logger.info(
            "ai.review_completed",
            pull_request_id=str(pull_request.id),
            reviewed_commit_sha=reviewed_sha,
            findings=len(validated.findings),
            dropped=validated.dropped,
            files_reviewed=prepared.files_reviewed,
            files_skipped=prepared.files_skipped,
        )
        return ReviewOutcome(review=review)

    async def _find_review(
        self, session: AsyncSession, pull_request_id: uuid.UUID, reviewed_sha: str
    ) -> PullRequestReview | None:
        stmt = select(PullRequestReview).where(
            PullRequestReview.pull_request_id == pull_request_id,
            PullRequestReview.reviewed_commit_sha == reviewed_sha,
            PullRequestReview.prompt_version == PROMPT_VERSION,
        )
        return (await session.execute(stmt)).scalar_one_or_none()


# Backwards-friendly alias used by the dispatcher wiring.
__all__ = ["PullRequestReviewService", "ReviewOutcome", "REVIEWABLE_SYNC_STATES"]
