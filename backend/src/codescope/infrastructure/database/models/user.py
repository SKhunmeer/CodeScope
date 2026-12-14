"""User model (dashboard users; no auth handled here)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from codescope.infrastructure.database.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from codescope.infrastructure.database.models.organization_membership import OrganizationMembership


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A CodeScope dashboard user."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # scrypt hash for dashboard login (Task 7). Nullable so existing
    # rows stay valid; password login fails closed when unset.
    password_hash: Mapped[str | None] = mapped_column(String(512), nullable=True)
    account_status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
