"""Authenticated principal and tenant context abstractions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum


class OrgRole(StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    MEMBER = "MEMBER"


class Permission(StrEnum):
    ORG_READ = "org:read"
    ORG_ADMIN = "org:admin"
    ORG_OWNER_ONLY = "org:owner_only"
    REPO_READ = "repo:read"
    REPO_WRITE = "repo:write"
    INSTALL_READ = "install:read"
    INSTALL_MANAGE = "install:manage"
    MEMBERSHIP_READ = "membership:read"
    MEMBERSHIP_MANAGE = "membership:manage"


ROLE_PERMISSIONS: dict[OrgRole, frozenset[Permission]] = {
    OrgRole.OWNER: frozenset(
        {
            Permission.ORG_READ,
            Permission.ORG_ADMIN,
            Permission.ORG_OWNER_ONLY,
            Permission.REPO_READ,
            Permission.REPO_WRITE,
            Permission.INSTALL_READ,
            Permission.INSTALL_MANAGE,
            Permission.MEMBERSHIP_READ,
            Permission.MEMBERSHIP_MANAGE,
        }
    ),
    OrgRole.ADMIN: frozenset(
        {
            Permission.ORG_READ,
            Permission.ORG_ADMIN,
            Permission.REPO_READ,
            Permission.REPO_WRITE,
            Permission.INSTALL_READ,
            Permission.INSTALL_MANAGE,
            Permission.MEMBERSHIP_READ,
            Permission.MEMBERSHIP_MANAGE,
        }
    ),
    OrgRole.MEMBER: frozenset(
        {
            Permission.ORG_READ,
            Permission.REPO_READ,
            Permission.INSTALL_READ,
            Permission.MEMBERSHIP_READ,
        }
    ),
}


def role_has_permission(role: OrgRole, permission: Permission) -> bool:
    """Centralized permission check (no scattered string compares)."""
    return permission in ROLE_PERMISSIONS[role]


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """Identity of the authenticated user (real auth wired later)."""

    user_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Resolved tenant context for the active request."""

    user: CurrentUser
    organization_id: uuid.UUID
    role: OrgRole
    membership_status: str
    organization_status: str


def require_permission(ctx: TenantContext, permission: Permission) -> None:
    """Raise PermissionError if the role lacks the permission (central check)."""
    if not role_has_permission(ctx.role, permission):
        raise PermissionError(f"permission denied: {permission.value}")
