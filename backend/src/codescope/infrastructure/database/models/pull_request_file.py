"""PullRequestFile model (Task 3: PR data ingestion).

One row per changed file in a pull request at the last successful
synchronization. Identity is (pull_request_id, filename), so repeated
synchronizations update the same row instead of duplicating it. A file
that disappears from the PR (force-push) is removed from this table at
sync time; see the sync service.

Tenant safety: the organization is stored on the row and must match the
parent pull request's organization. The database enforces this with a
composite foreign key to pull_requests(id, organization_id).

``patch`` is nullable: GitHub omits patches for large files and binary
changes them. ``patch_missing`` records that explicitly so a later task
never mistakes a missing patch for an empty diff.

``status`` stores the GitHub file status verbatim (added, modified,
removed, renamed, and any future values GitHub adds), bounded by a
check constraint over the known values.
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
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.pull_request import PullRequest

STATUS_ADDED = "added"
STATUS_MODIFIED = "modified"
STATUS_REMOVED = "removed"
STATUS_RENAMED = "renamed"

ALL_STATUSES = (STATUS_ADDED, STATUS_MODIFIED, STATUS_REMOVED, STATUS_RENAMED)

# Ingestion completeness for the parent PR sync (stored on pull_requests
# via its sync-state columns; file rows carry only their own flags).
PATCH_AVAILABLE = "available"
PATCH_MISSING = "missing"


class PullRequestFile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One changed file in a pull request."""

    __tablename__ = "pull_request_files"
    __table_args__ = (
        UniqueConstraint(
            "pull_request_id", "filename", name="uq_pull_request_file_path"
        ),
        # Tenant consistency: file organization must match its PR.
        ForeignKeyConstraint(
            ["pull_request_id", "organization_id"],
            ["pull_requests.id", "pull_requests.organization_id"],
            name="fk_pull_request_file_pr_tenant_consistent",
        ),
        CheckConstraint(
            "file_status IN ('added','modified','removed','renamed')",
            name="ck_pull_request_file_status",
        ),
        CheckConstraint("additions >= 0", name="ck_pull_request_file_additions"),
        CheckConstraint("deletions >= 0", name="ck_pull_request_file_deletions"),
        CheckConstraint("changes >= 0", name="ck_pull_request_file_changes"),
        Index(
            "ix_pull_request_files_pr_status", "pull_request_id", "file_status"
        ),
        Index(
            "ix_pull_request_files_org_sync",
            "organization_id",
            "synced_at",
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
    filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    previous_filename: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(
        "file_status", String(50), nullable=False
    )
    additions: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    deletions: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    changes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    # Unified diff for this file when GitHub provides one. Null when
    # GitHub omits the patch (large or binary files). `patch_missing`
    # makes that state explicit rather than ambiguous.
    patch: Mapped[str | None] = mapped_column(Text, nullable=True)
    patch_missing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # File sha from the API when present (blob sha); nullable.
    blob_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Head commit this file data belongs to (the PR head SHA at sync).
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    # Last successful synchronization that wrote this row.
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    pull_request: Mapped["PullRequest"] = relationship(
        back_populates="files",
        foreign_keys=[pull_request_id],
    )
    organization: Mapped["Organization"] = relationship(
        back_populates="pull_request_files",
        foreign_keys=[organization_id],
    )
