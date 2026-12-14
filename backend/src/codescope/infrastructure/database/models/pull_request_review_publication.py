"""PullRequestReviewPublication model (Task 5: GitHub review publishing).

One publication row per AI review. The row is the durable publishing
intent, created before any GitHub call. One row per review (unique
review_id) makes duplicate publishing jobs impossible at the database
level; the worker claim leases decide which worker runs it.

Statuses: pending -> publishing -> published / partially_published /
retry / reconciling / failed / superseded. ``reconciling`` means the
last POST outcome is uncertain and the next attempt must search GitHub
for the review marker before creating anything new. GitHub has no
idempotency key for review creation, so this is at-least-once with
reconciliation, not exactly-once.

Tenant safety mirrors the review tables: composite foreign keys force
organization to match the review, the pull request, and the repository.
``failure_reason`` holds fixed machine codes only, never GitHub
response bodies or tokens.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.pull_request import PullRequest
    from codescope.infrastructure.database.models.pull_request_review import PullRequestReview
    from codescope.infrastructure.database.models.repository import Repository

PUB_PENDING = "pending"
PUB_PUBLISHING = "publishing"
PUB_RECONCILING = "reconciling"
PUB_PARTIALLY_PUBLISHED = "partially_published"
PUB_PUBLISHED = "published"
PUB_RETRY = "retry"
PUB_FAILED = "failed"
PUB_SUPERSEDED = "superseded"

ALL_PUBLICATION_STATUSES = (
    PUB_PENDING,
    PUB_PUBLISHING,
    PUB_RECONCILING,
    PUB_PARTIALLY_PUBLISHED,
    PUB_PUBLISHED,
    PUB_RETRY,
    PUB_FAILED,
    PUB_SUPERSEDED,
)


class PullRequestReviewPublication(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Durable GitHub publishing state for one persisted AI review."""

    __tablename__ = "pull_request_review_publications"
    __table_args__ = (
        UniqueConstraint(
            "review_id", name="uq_pull_request_review_publication_review"
        ),
        UniqueConstraint(
            "github_review_id", name="uq_pull_request_review_publication_github_review"
        ),
        UniqueConstraint("id", "organization_id", name="uq_pull_request_review_publication_id_org"),
        ForeignKeyConstraint(
            ["review_id", "organization_id"],
            ["pull_request_reviews.id", "pull_request_reviews.organization_id"],
            name="fk_publication_review_tenant_consistent",
        ),
        ForeignKeyConstraint(
            ["pull_request_id", "organization_id"],
            ["pull_requests.id", "pull_requests.organization_id"],
            name="fk_publication_pr_tenant_consistent",
        ),
        ForeignKeyConstraint(
            ["repository_id", "organization_id"],
            ["repositories.id", "repositories.organization_id"],
            name="fk_publication_repository_tenant_consistent",
        ),
        CheckConstraint(
            "status IN ('pending','publishing','reconciling',"
            "'partially_published','published','retry','failed','superseded')",
            name="ck_pull_request_review_publication_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_publication_attempt_count"),
        CheckConstraint("max_attempts >= 1", name="ck_publication_max_attempts"),
        Index(
            "ix_publications_status_next_retry",
            "status",
            "next_retry_at",
            "created_at",
        ),
        Index(
            "ix_publications_org_status",
            "organization_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_publications_claim_expiry",
            "status",
            "claim_expires_at",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    pull_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    reviewed_commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    publication_status: Mapped[str] = mapped_column(
        "status", String(50), nullable=False, default=PUB_PENDING, server_default=PUB_PENDING
    )
    github_review_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    github_review_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Fixed machine code only (for example "github_rate_limited").
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Set after a 422 on the full review: the next (bounded) attempt
    # publishes a summary-only review instead of guessing positions.
    summary_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    review: Mapped["PullRequestReview"] = relationship(
        back_populates="publication",
        foreign_keys=[review_id],
    )
    pull_request: Mapped["PullRequest"] = relationship(
        foreign_keys=[pull_request_id],
    )
    repository: Mapped["Repository"] = relationship(
        foreign_keys=[repository_id],
    )
    organization: Mapped["Organization"] = relationship(
        foreign_keys=[organization_id],
        overlaps="review_publications",
    )
