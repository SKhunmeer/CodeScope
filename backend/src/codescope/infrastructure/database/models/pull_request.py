"""PullRequest model (Task 2: PR webhook handling).

One row per GitHub pull request, owned by an organization through its
repository. Identity is the GitHub PR node ID plus the repository-scoped
PR number; both are unique so repeated webhook deliveries and repeated
``synchronize`` events update the same row instead of duplicating it.

Tenant safety mirrors ``Repository``: organization and repository must
agree through the composite foreign key, so a pull request can never
point at a repository owned by a different organization.

``pr_state`` values: ``open`` or ``closed``. ``merged`` is kept as its
own boolean because GitHub reports a closed PR with ``merged=true``;
storing both keeps the webhook facts without losing the distinction.
``last_delivery_id`` records the most recent processed delivery for
debugging and idempotency checks; receipt-level deduplication already
happens on ``github_webhook_receipts``.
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
    from codescope.infrastructure.database.models.pull_request_file import PullRequestFile
    from codescope.infrastructure.database.models.pull_request_review import PullRequestReview
    from codescope.infrastructure.database.models.repository import Repository

STATE_OPEN = "open"
STATE_CLOSED = "closed"

ALL_STATES = (STATE_OPEN, STATE_CLOSED)

# File ingestion sync state (Task 3). Stored on pull_requests so a
# partial or truncated ingestion is visible without joining files.
SYNC_PENDING = "pending"
SYNC_COMPLETE = "complete"
SYNC_PARTIAL = "partial"
SYNC_TRUNCATED = "truncated"
SYNC_FAILED = "failed"

ALL_SYNC_STATES = (SYNC_PENDING, SYNC_COMPLETE, SYNC_PARTIAL, SYNC_TRUNCATED, SYNC_FAILED)


class PullRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A GitHub pull request persisted from webhook events."""

    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_pull_request_id_org"),
        UniqueConstraint("github_pr_id", name="uq_pull_request_github_pr_id"),
        UniqueConstraint(
            "repository_id", "github_pr_number", name="uq_pull_request_repo_number"
        ),
        # Tenant consistency: a PR's organization must match its repository.
        ForeignKeyConstraint(
            ["repository_id", "organization_id"],
            ["repositories.id", "repositories.organization_id"],
            name="fk_pull_request_repository_tenant_consistent",
        ),
        CheckConstraint(
            "pr_state IN ('open','closed')", name="ck_pull_request_state"
        ),
        CheckConstraint(
            "github_pr_number >= 1", name="ck_pull_request_number_positive"
        ),
        CheckConstraint(
            "files_sync_state IN ('pending','complete','partial','truncated','failed')",
            name="ck_pull_request_files_sync_state",
        ),
        Index(
            "ix_pull_requests_org_state", "organization_id", "pr_state", "updated_at"
        ),
        Index(
            "ix_pull_requests_repo_state", "repository_id", "pr_state", "updated_at"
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
    # GitHub node ID (globally unique) and per-repository PR number.
    github_pr_id: Mapped[str] = mapped_column(String(255), nullable=False)
    github_pr_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    # PR body can be long; keep it as text, truncated by the service layer.
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column("pr_state", String(50), nullable=False, default=STATE_OPEN)
    merged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    draft: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Branch names from head.ref / base.ref.
    head_branch: Mapped[str] = mapped_column(String(512), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(512), nullable=False)
    # Commit SHAs from head.sha / base.sha.
    head_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Author login from user.login; no user row is created from a webhook.
    author_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    author_github_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Raw pull_request object as received, for later tasks. JSONB on
    # PostgreSQL; plain JSON elsewhere (SQLite tests) via a variant.
    payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    # Most recent processed delivery and the GitHub-side timestamps.
    last_delivery_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    github_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    github_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    github_closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    github_merged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # --- File ingestion sync state (Task 3) --- #
    files_sync_state: Mapped[str] = mapped_column(
        String(50), nullable=False, default=SYNC_PENDING, server_default=SYNC_PENDING
    )
    files_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    files_synced_head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    files_expected_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    files_stored_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    organization: Mapped["Organization"] = relationship(
        back_populates="pull_requests",
        foreign_keys=[organization_id],
    )
    repository: Mapped["Repository"] = relationship(
        back_populates="pull_requests",
        foreign_keys=[repository_id],
    )
    files: Mapped[list["PullRequestFile"]] = relationship(
        back_populates="pull_request",
        cascade="all, delete-orphan",
        foreign_keys="PullRequestFile.pull_request_id",
    )
    reviews: Mapped[list["PullRequestReview"]] = relationship(
        back_populates="pull_request",
        cascade="all, delete-orphan",
        foreign_keys="PullRequestReview.pull_request_id",
    )
