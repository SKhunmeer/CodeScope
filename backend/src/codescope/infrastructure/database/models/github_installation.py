"""GitHubInstallation model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization import Organization
    from codescope.infrastructure.database.models.repository import Repository


class GitHubInstallation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """GitHub App installation associated with an organization."""

    __tablename__ = "github_installations"
    __table_args__ = (
        UniqueConstraint("github_installation_id", name="uq_github_installation_github_id"),
        # Required for composite FK from repositories to enforce (installation_id, org_id) consistency.
        UniqueConstraint("id", "organization_id", name="uq_github_installation_id_org"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    github_installation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_login: Mapped[str] = mapped_column(String(255), nullable=False)
    account_type: Mapped[str] = mapped_column(String(50), nullable=False)
    installation_status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")

    organization: Mapped["Organization"] = relationship(back_populates="github_installations")
    repositories: Mapped[list["Repository"]] = relationship(
        back_populates="github_installation",
        cascade="all, delete-orphan",
        foreign_keys="Repository.github_installation_id",
    )
