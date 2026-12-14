"""Repository model with tenant-consistent installation FK."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.github_installation import GitHubInstallation
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.pull_request import PullRequest


class Repository(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A GitHub repository connected through an installation (tenant-owned)."""

    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("github_repository_id", name="uq_repository_github_repo_id"),
        # Required for composite FK from pull_requests to enforce (id, org) consistency.
        UniqueConstraint("id", "organization_id", name="uq_repository_id_org"),
        # Ensure (id, organization_id) exists on github_installations for tenant consistency.
        ForeignKeyConstraint(
            ["github_installation_id", "organization_id"],
            ["github_installations.id", "github_installations.organization_id"],
            name="fk_repository_installation_tenant_consistent",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    github_installation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    github_repository_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(512), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(255), nullable=False, default="main")
    is_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    repository_status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")

    organization: Mapped["Organization"] = relationship(
        back_populates="repositories",
        foreign_keys=[organization_id],
    )
    github_installation: Mapped["GitHubInstallation"] = relationship(
        back_populates="repositories",
        foreign_keys=[github_installation_id],
    )
    pull_requests: Mapped[list["PullRequest"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
        foreign_keys="PullRequest.repository_id",
    )
