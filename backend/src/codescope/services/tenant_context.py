"""Resolve and enforce tenant context from DB (fail closed)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.auth.context import CurrentUser, OrgRole, TenantContext
from codescope.auth.errors import (
    AuthenticationRequiredError,
    InactiveAccountError,
    MembershipNotFoundError,
)
from codescope.infrastructure.database.models import Organization, OrganizationMembership, User


async def resolve_tenant_context(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    organization_id: uuid.UUID,
) -> TenantContext:
    """
    Load user + membership + organization and enforce active states.
    Fails closed: missing/invalid -> authz errors (mapped to 401/403 by API layer).
    """
    user = await session.get(User, user_id)
    if user is None:
        raise AuthenticationRequiredError("user not found")

    # Treat non-active accounts as unauthenticated/forbidden depending on policy; use 403 for inactive
    if getattr(user, "account_status", "active") != "active":
        raise InactiveAccountError("user account is inactive")

    stmt = (
        select(OrganizationMembership, Organization)
        .join(Organization, Organization.id == OrganizationMembership.organization_id)
        .where(
            OrganizationMembership.user_id == user_id,
            OrganizationMembership.organization_id == organization_id,
        )
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise MembershipNotFoundError("no membership for user in organization")

    membership, org = row
    if getattr(membership, "status", "active") != "active":
        raise InactiveAccountError("membership is inactive")
    if getattr(org, "status", "active") != "active":
        raise InactiveAccountError("organization is inactive")

    try:
        role = OrgRole(str(membership.role).upper())
    except ValueError as exc:
        raise InactiveAccountError("invalid membership role") from exc

    return TenantContext(
        user=CurrentUser(user_id=user.id),
        organization_id=org.id,
        role=role,
        membership_status=membership.status,
        organization_status=org.status,
    )
