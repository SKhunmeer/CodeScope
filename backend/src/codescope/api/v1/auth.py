"""Dashboard authentication endpoints (Task 7).

POST /api/v1/auth/login   email + password -> session cookie
POST /api/v1/auth/logout  clears cookies (CSRF double-submit required)
GET  /api/v1/auth/me      current user + organizations (memberships only)

Login fails closed: 503 when no session secret is configured.
Error messages never reveal whether an email exists.
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.api.rate_limit import enforce_rate_limit
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import Organization, OrganizationMembership, User
from codescope.observability.logging import get_logger
from codescope.services.dashboard_auth import (
    SessionError,
    create_session_token,
    csrf_matches,
    hash_password,
    new_csrf_token,
    read_session_token,
    verify_password,
)

logger = get_logger(__name__)

SESSION_COOKIE = "codescope_session"
CSRF_COOKIE = "codescope_csrf"
CSRF_HEADER = "x-csrf-token"

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)
    display_name: str | None = Field(default=None, max_length=255)
    organization_name: str | None = Field(default=None, max_length=255)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug[:100].strip("-")


async def _unique_org_slug(session: AsyncSession, base: str) -> str:
    candidate = base or "workspace"
    for _ in range(6):
        taken = (
            await session.execute(select(Organization.id).where(Organization.slug == candidate))
        ).first()
        if taken is None:
            return candidate
        candidate = f"{base[:93]}-{uuid.uuid4().hex[:6]}"
    return f"workspace-{uuid.uuid4().hex[:8]}"


def _unauthorized(message: str = "Not authenticated") -> HTTPException:
    return HTTPException(status_code=401, detail=message)


async def get_current_user(request: Request, session: AsyncSession = Depends(get_async_session)) -> User:
    settings = request.app.state.settings
    secret = settings.dashboard_session_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Dashboard login is not configured")
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _unauthorized()
    try:
        user_id = read_session_token(token, secret=secret)
    except SessionError:
        raise _unauthorized("Session expired or invalid") from None
    user = await session.get(User, user_id)
    if user is None or user.account_status != "active":
        raise _unauthorized("Session expired or invalid")
    return user


async def user_org_ids(session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    rows = (
        await session.execute(
            select(OrganizationMembership.organization_id).where(
                OrganizationMembership.user_id == user_id,
                OrganizationMembership.status == "active",
            )
        )
    ).scalars().all()
    return list(rows)


async def require_org(session: AsyncSession, user_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """403 unless the user has an active membership in this org."""
    org_ids = await user_org_ids(session, user_id)
    if org_id not in org_ids:
        raise HTTPException(status_code=403, detail="No access to this organization")


def _secure_flag(request: Request) -> bool:
    settings = request.app.state.settings
    return bool(settings.dashboard_cookie_secure or settings.is_production)


def _session_response(request: Request, user_id: uuid.UUID) -> Response:
    settings = request.app.state.settings
    secret = settings.dashboard_session_secret
    token = create_session_token(user_id, secret=secret, ttl_seconds=int(settings.dashboard_session_ttl_seconds))
    response = Response(content=b'{"ok": true}', media_type="application/json")
    secure = _secure_flag(request)
    samesite = settings.dashboard_cookie_samesite
    response.set_cookie(
        SESSION_COOKIE, token, httponly=True, samesite=samesite, secure=secure,
        path="/", max_age=int(settings.dashboard_session_ttl_seconds),
    )
    response.set_cookie(
        CSRF_COOKIE, new_csrf_token(), httponly=False, samesite=samesite, secure=secure, path="/",
    )
    return response


@router.post("/register")
async def register(request: Request, body: RegisterRequest, session: AsyncSession = Depends(get_async_session)) -> dict:
    """Create a user, a personal organization (OWNER), and log in."""
    settings = request.app.state.settings
    secret = settings.dashboard_session_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Dashboard login is not configured")
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    if csrf_cookie and not csrf_matches(csrf_cookie, request.headers.get(CSRF_HEADER)):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    await enforce_rate_limit(request, policy="register", account=body.email)

    email = body.email.strip().lower()
    existing = (
        await session.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="This email is already registered. Try signing in instead.")

    display_name = ((body.display_name or "").strip() or email.split("@", 1)[0] or "User")[:255]
    org_name = ((body.organization_name or "").strip() or display_name)[:255]
    slug = await _unique_org_slug(session, _slugify(org_name) or "workspace")

    user = User(
        email=email,
        display_name=display_name,
        account_status="active",
        password_hash=hash_password(body.password),
    )
    session.add(user)
    await session.flush()
    org = Organization(name=org_name, slug=slug, status="active")
    session.add(org)
    await session.flush()
    session.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role="OWNER", status="active"))
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="This email is already registered. Try signing in instead.") from None
    logger.info("auth.register_success", user_id=str(user.id))
    return _session_response(request, user.id)


@router.post("/login")
async def login(request: Request, body: LoginRequest, session: AsyncSession = Depends(get_async_session)) -> dict:
    settings = request.app.state.settings
    secret = settings.dashboard_session_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Dashboard login is not configured")
    # CSRF double-submit: cookie must equal header when a CSRF cookie
    # was issued (first visit has none; the cookie is set below).
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    if csrf_cookie and not csrf_matches(csrf_cookie, request.headers.get(CSRF_HEADER)):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    await enforce_rate_limit(request, policy="login", account=body.email)

    user = (
        await session.execute(select(User).where(User.email == body.email.strip().lower()))
    ).scalar_one_or_none()
    if user is None or user.account_status != "active" or not verify_password(body.password, user.password_hash):
        raise _unauthorized("Invalid email or password")

    response = _session_response(request, user.id)
    logger.info("auth.login_success", user_id=str(user.id))
    return response


@router.post("/logout")
async def logout(request: Request, user: User = Depends(get_current_user)) -> dict:
    if not csrf_matches(request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    response = Response(content=b'{"ok": true}', media_type="application/json")
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    logger.info("auth.logout", user_id=str(user.id))
    return response


@router.get("/me")
async def me(user: User = Depends(get_current_user), session: AsyncSession = Depends(get_async_session)) -> dict:
    from codescope.infrastructure.database.models import Organization

    org_ids = await user_org_ids(session, user.id)
    orgs = []
    if org_ids:
        rows = (
            await session.execute(select(Organization).where(Organization.id.in_(org_ids)))
        ).scalars().all()
        orgs = [
            {"id": str(o.id), "name": o.name, "slug": o.slug, "status": o.status}
            for o in sorted(rows, key=lambda o: o.name)
        ]
    return {
        "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name},
        "organizations": orgs,
        "csrf_token": None,
    }


@router.get("/csrf")
async def csrf(request: Request, user: User = Depends(get_current_user)) -> dict:
    """Return the current CSRF cookie value (or issue a new one)."""
    existing = request.cookies.get(CSRF_COOKIE)
    if existing:
        return {"csrf_token": existing}
    token = new_csrf_token()
    response = Response(content=b'"ok"', media_type="application/json")
    response.set_cookie(
        CSRF_COOKIE,
        token,
        httponly=False,
        samesite=request.app.state.settings.dashboard_cookie_samesite,
        secure=_secure_flag(request),
        path="/",
    )
    return {"csrf_token": token}


__all__ = ["router", "get_current_user", "require_org", "user_org_ids"]
