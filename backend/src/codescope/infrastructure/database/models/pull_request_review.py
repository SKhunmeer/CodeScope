"""PullRequestReview and ReviewFinding models (Task 4: AI review engine).

One review row per (pull request, reviewed head SHA, prompt version):
the identity of a review is the commit it analyzed. A new head SHA is a
new review; the same SHA is never reviewed twice (unique key), so a
redelivered webhook cannot duplicate a review. Findings belong to one
review and carry the file, optional line range, severity, category,
confidence, and status.

Tenant safety mirrors the PR and file tables: organization must match
the pull request (composite foreign key), and findings must match
their review's organization through the same pattern.

Review status: `completed` (findings persisted), `failed` (provider or
validation failure; the row records the sanitized reason and no
finding is kept from that attempt). A review row is created only after
a successful provider call returns valid structured output, so there
is no `pending` review row to clean up: retry is the worker's job.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.pull_request import PullRequest
    from codescope.infrastructure.database.models.pull_request_review_publication import (
        PullRequestReviewPublication,
    )

REVIEW_COMPLETED = "completed"
REVIEW_FAILED = "failed"

ALL_REVIEW_STATUSES = (REVIEW_COMPLETED, REVIEW_FAILED)

FINDING_OPEN = "open"

SEVERITY_CRITICAL = "critical"
SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"
SEVERITY_INFO = "info"

ALL_SEVERITIES = (
    SEVERITY_CRITICAL,
    SEVERITY_HIGH,
    SEVERITY_MEDIUM,
    SEVERITY_LOW,
    SEVERITY_INFO,
)

CATEGORIES = (
    "security",
    "logic",
    "null_handling",
    "error_handling",
    "performance",
    "resource_handling",
    "regression",
    "maintainability",
)

FINDING_STATUSES = ("open", "acknowledged", "resolved", "dismissed")

# Inline publishing state per finding (Task 5). `pending` before any
# publication attempt; `published_inline` only after GitHub accepted
# the comment; `summary_only` when the finding fell back to the review
# summary; `not_attempted` when a superseded/failed publication never
# evaluated the finding.
INLINE_PENDING = "pending"
INLINE_PUBLISHED = "published_inline"
INLINE_SUMMARY_ONLY = "summary_only"
INLINE_NOT_ATTEMPTED = "not_attempted"

ALL_INLINE_STATUSES = (
    INLINE_PENDING,
    INLINE_PUBLISHED,
    INLINE_SUMMARY_ONLY,
    INLINE_NOT_ATTEMPTED,
)


class PullRequestReview(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One AI review of one pull request at one commit."""

    __tablename__ = "pull_request_reviews"
    __table_args__ = (
        # One review per PR + commit + prompt version. This is the
        # duplicate-prevention key: the same SHA is never re-reviewed.
        UniqueConstraint(
            "pull_request_id",
            "reviewed_commit_sha",
            "prompt_version",
            name="uq_pull_request_review_commit",
        ),
        UniqueConstraint("id", "organization_id", name="uq_pull_request_review_id_org"),
        ForeignKeyConstraint(
            ["pull_request_id", "organization_id"],
            ["pull_requests.id", "pull_requests.organization_id"],
            name="fk_pull_request_review_pr_tenant_consistent",
        ),
        CheckConstraint(
            "review_status IN ('completed','failed')",
            name="ck_pull_request_review_status",
        ),
        CheckConstraint("finding_count >= 0", name="ck_pull_request_review_finding_count"),
        CheckConstraint("attempt_count >= 0", name="ck_pull_request_review_attempt_count"),
        Index(
            "ix_pull_request_reviews_pr_commit",
            "pull_request_id",
            "reviewed_commit_sha",
        ),
        Index(
            "ix_pull_request_reviews_org_created",
            "organization_id",
            "created_at",
        ),
    )

    pull_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    reviewed_commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(100), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=REVIEW_COMPLETED
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    finding_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_reviewed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    # Sanitized failure reason (typed reason only, never provider text
    # dumps, keys, or prompt content). Set only on failed reviews.
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Raw structured provider output kept for audit. JSONB on PostgreSQL;
    # plain JSON elsewhere (SQLite tests) via a variant.
    raw_output: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    # Task 11 RAG metadata: whether repository context was retrieved for
    # this review, how many chunks were injected, and a bounded source
    # list (chunk id, file, line range, similarity). No chunk bodies.
    rag_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    rag_chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rag_sources: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    pull_request: Mapped["PullRequest"] = relationship(
        back_populates="reviews",
        foreign_keys=[pull_request_id],
    )
    organization: Mapped["Organization"] = relationship(
        back_populates="pull_request_reviews",
        foreign_keys=[organization_id],
    )
    findings: Mapped[list["ReviewFinding"]] = relationship(
        back_populates="review",
        cascade="all, delete-orphan",
        foreign_keys="ReviewFinding.review_id",
    )
    publication: Mapped["PullRequestReviewPublication | None"] = relationship(
        back_populates="review",
        cascade="all, delete-orphan",
        uselist=False,
        foreign_keys="PullRequestReviewPublication.review_id",
    )


class ReviewFinding(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One structured AI review finding on one changed file."""

    __tablename__ = "review_findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["review_id", "organization_id"],
            ["pull_request_reviews.id", "pull_request_reviews.organization_id"],
            name="fk_review_finding_review_tenant_consistent",
        ),
        CheckConstraint(
            "severity IN ('critical','high','medium','low','info')",
            name="ck_review_finding_severity",
        ),
        CheckConstraint(
            "category IN ('security','logic','null_handling','error_handling','performance','resource_handling','regression','maintainability')",
            name="ck_review_finding_category",
        ),
        CheckConstraint(
            "finding_status IN ('open','acknowledged','resolved','dismissed')",
            name="ck_review_finding_status",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 100",
            name="ck_review_finding_confidence",
        ),
        CheckConstraint(
            "line_start IS NULL OR line_start >= 1",
            name="ck_review_finding_line_start",
        ),
        CheckConstraint(
            "line_end IS NULL OR line_end >= 1",
            name="ck_review_finding_line_end",
        ),
        CheckConstraint(
            "line_start IS NULL OR line_end IS NULL OR line_end >= line_start",
            name="ck_review_finding_line_range",
        ),
        CheckConstraint(
            "inline_status IN ('pending','published_inline','summary_only','not_attempted')",
            name="ck_review_finding_inline_status",
        ),
        Index("ix_review_findings_review", "review_id", "severity"),
        Index("ix_review_findings_org_status", "organization_id", "finding_status"),
        Index("ix_review_findings_pr_commit", "pull_request_id", "reviewed_commit_sha"),
    )

    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    pull_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pull_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    reviewed_commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    line_start: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    line_end: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    severity: Mapped[str] = mapped_column(String(50), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggested_fix: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False)
    finding_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=FINDING_OPEN, server_default=FINDING_OPEN
    )
    # Task 5 inline publishing outcome. `inline_reason` holds a fixed
    # machine code for the summary-only fallback (never GitHub bodies).
    inline_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=INLINE_PENDING, server_default=INLINE_PENDING
    )
    inline_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    github_comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    review: Mapped["PullRequestReview"] = relationship(
        back_populates="findings",
        foreign_keys=[review_id],
    )
    organization: Mapped["Organization"] = relationship(
        back_populates="review_findings",
        foreign_keys=[organization_id],
    )
