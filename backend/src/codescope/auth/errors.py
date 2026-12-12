"""Authorization-related exceptions mapped to HTTP semantics."""

from __future__ import annotations


class AuthError(Exception):
    """Base for auth/authorization failures."""


class AuthenticationRequiredError(AuthError):
    """No valid principal could be established (-> 401)."""


class MembershipNotFoundError(AuthError):
    """User has no membership in the requested org (-> 403 or 404 depending on policy)."""


class InactiveAccountError(AuthError):
    """User or membership/org inactive (-> 403)."""


class PermissionDeniedError(AuthError):
    """Authenticated but lacks permission (-> 403)."""


class TenantResourceNotFoundError(AuthError):
    """Resource not found within the tenant scope (-> 404; avoid leaking cross-tenant existence)."""
