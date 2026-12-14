"""Organization (tenant) model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.github_installation import GitHubInstallation
    from codescope.infrastructure.database.models.organization_membership import OrganizationMembership
    from codescope.infrastructure.database.models.pull_request import PullRequest
    from codescope.infrastructure.database.models.pull_request_file import PullRequestFile
    from codescope.infrastructure.database.models.pull_request_review import PullRequestReview, ReviewFinding
    from codescope.infrastructure.database.models.pull_request_review_publication import PullRequestReviewPublication
    from codescope.infrastructure.database.models.repository import Repository


class Organization(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Tenant root: an organization using CodeScope."""

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    github_installations: Mapped[list["GitHubInstallation"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    repositories: Mapped[list["Repository"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        foreign_keys="Repository.organization_id",
    )
    pull_requests: Mapped[list["PullRequest"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        foreign_keys="PullRequest.organization_id",
    )
    pull_request_files: Mapped[list["PullRequestFile"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        foreign_keys="PullRequestFile.organization_id",
    )
    pull_request_reviews: Mapped[list["PullRequestReview"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        foreign_keys="PullRequestReview.organization_id",
    )
    review_findings: Mapped[list["ReviewFinding"]] = relationship(
        back_populates="organization",
        cascade="all, delete-orphan",
        foreign_keys="ReviewFinding.organization_id",
    )
    review_publications: Mapped[list["PullRequestReviewPublication"]] = relationship(
        cascade="all, delete-orphan",
        foreign_keys="PullRequestReviewPublication.organization_id",
    )
