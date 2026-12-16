"""HTTP integration for API rate limiting (Task 8)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codescope.services.rate_limiting import (
    RateLimiter,
    build_rules,
    parse_trusted_proxies,
    resolve_client_ip,
)

if TYPE_CHECKING:
    from fastapi import Request


async def enforce_rate_limit(
    request: Request,
    *,
    policy: str,
    account: str | None = None,
    user_id: str | None = None,
) -> None:
    """Apply the named rate-limit policy to this request.

    Raises RateLimitExceededError (handled as HTTP 429) when a limit is hit.
    """
    settings = request.app.state.settings
    if not settings.rate_limit_enabled:
        return
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        limiter = RateLimiter(settings)
    peer_host = request.client.host if request.client else None
    forwarded_for = request.headers.get("x-forwarded-for")
    client_ip = resolve_client_ip(
        peer_host,
        forwarded_for,
        parse_trusted_proxies(settings.rate_limit_trusted_proxies),
    )
    rules = build_rules(
        settings,
        policy,
        client_ip=client_ip,
        account=account,
        user_id=user_id,
    )
    await limiter.check(rules)


__all__ = ["enforce_rate_limit"]
