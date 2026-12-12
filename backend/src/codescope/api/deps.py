"""FastAPI dependencies for authentication and tenant context."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.auth.context import Permission, TenantContext, require_permission
from codescope.auth.errors import (
    AuthenticationRequiredError,
    InactiveAccountError,
    MembershipNotFoundError,
)
from codescope.config import get_settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.services.tenant_context import resolve_tenant_context


async def get_current_user_id(
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
) -> uuid.UUID:
    """
    TEMPORARY principal extraction boundary (replace with real auth later).

    This mechanism is ONLY permitted in development/test environments.
    Production must fail closed: any attempt to use this header-based identity is rejected.
    """
    settings = get_settings()
    if settings.is_production:
        # Fail closed in production: never accept header-based temporary auth.
        raise HTTPException(status_code=401, detail="authentication required")

    if not x_user_id:
        raise HTTPException(status_code=401, detail="missing authentication principal")
    try:
        return uuid.UUID(x_user_id)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="invalid authentication principal") from exc


async def get_tenant_context(
    organization_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_async_session)],
    user_id: Annotated[uuid.UUID, Depends(get_current_user_id)],
) -> TenantContext:
    """
    Resolve tenant context for the requested organization.

    organization_id MUST come from a trusted path/query parameter validated by route,
    but authorization is enforced here (membership + active states).
    """
    try:
        return await resolve_tenant_context(session, user_id=user_id, organization_id=organization_id)
    except AuthenticationRequiredError as exc:
        raise HTTPException(status_code=401, detail="authentication required") from exc
    except InactiveAccountError as exc:
        raise HTTPException(status_code=403, detail="account or membership inactive") from exc
    except MembershipNotFoundError as exc:
        # Avoid leaking existence: treat as forbidden for access attempts
        raise HTTPException(status_code=403, detail="not a member of this organization") from exc


def require_perm(permission: Permission):
    """Dependency factory: enforce a permission on the resolved tenant context."""

    async def _dep(ctx: Annotated[TenantContext, Depends(get_tenant_context)]) -> TenantContext:
        try:
            require_permission(ctx, permission)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="insufficient permissions") from exc
        return ctx

    return _dep
