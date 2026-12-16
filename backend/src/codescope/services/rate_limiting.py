"""Distributed API rate limiting (Task 8).

Fixed-window counters in Redis. Each increment and its expiry are one Lua
script, so the operation is atomic across every API instance that shares
the same Redis server.

Rules for sensitive endpoints:
- login: per client IP and per normalized account identifier (strict)
- register: per client IP and per normalized account identifier (strict)
- GitHub installation associate/sync: per client IP and per user id (moderate)

Safety properties:
- Identifiers are SHA-256 hashed before they become Redis key parts. Raw IPs,
  emails, and user ids are never stored in keys or written to logs.
- Client IP is taken from the direct peer. X-Forwarded-For is read only when
  the peer is in the configured trusted-proxy list, and only from the right
  until the first untrusted hop. Malformed headers are ignored.
- Redis missing or unreachable: fail open with a warning log. Requests are
  allowed so the API stays available; /health/ready still reports Redis state.
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from codescope.observability.logging import get_logger

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)

_KEY_PREFIX = "codescope:ratelimit"
_MAX_FORWARDED_FOR_LENGTH = 8192

# Atomic fixed-window counter. Returns {count, ttl_seconds}.
_FIXED_WINDOW_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

POLICY_MESSAGES = {
    "login": "Too many login attempts. Try again later.",
    "register": "Too many registration attempts. Try again later.",
    "installation_manage": "Too many installation requests. Try again later.",
}


class RateLimitExceededError(Exception):
    """Raised when a request exceeds a configured rate limit."""

    def __init__(self, *, retry_after: int, message: str) -> None:
        self.retry_after = max(1, int(retry_after))
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class RateLimitRule:
    """One counter to check: a hashed key, limit, and window."""

    policy: str
    dimension: str
    key: str
    limit: int
    window_seconds: int
    message: str


def normalize_account(identifier: str | None) -> str | None:
    """Normalize an account identifier (email) the same way login does."""
    if not identifier:
        return None
    value = identifier.strip().lower()
    return value or None


def hashed_key(policy: str, dimension: str, value: str) -> str:
    """Build a Redis key without putting the raw identifier in it."""
    digest = hashlib.sha256(f"{policy}:{dimension}:{value}".encode("utf-8")).hexdigest()[:32]
    return f"{_KEY_PREFIX}:{policy}:{dimension}:{digest}"


def build_rules(
    settings: Settings,
    policy: str,
    *,
    client_ip: str,
    account: str | None = None,
    user_id: str | None = None,
) -> list[RateLimitRule]:
    """Build the rule set for one protected request."""
    message = POLICY_MESSAGES[policy]
    ip_key = hashed_key(policy, "ip", client_ip)

    if policy == "login":
        rules = [
            RateLimitRule(
                policy=policy,
                dimension="ip",
                key=ip_key,
                limit=settings.rate_limit_login_ip_limit,
                window_seconds=settings.rate_limit_login_ip_window_seconds,
                message=message,
            )
        ]
        normalized = normalize_account(account)
        if normalized:
            rules.append(
                RateLimitRule(
                    policy=policy,
                    dimension="account",
                    key=hashed_key(policy, "account", normalized),
                    limit=settings.rate_limit_login_account_limit,
                    window_seconds=settings.rate_limit_login_account_window_seconds,
                    message=message,
                )
            )
        return rules

    if policy == "register":
        rules = [
            RateLimitRule(
                policy=policy,
                dimension="ip",
                key=ip_key,
                limit=settings.rate_limit_register_ip_limit,
                window_seconds=settings.rate_limit_register_ip_window_seconds,
                message=message,
            )
        ]
        normalized = normalize_account(account)
        if normalized:
            rules.append(
                RateLimitRule(
                    policy=policy,
                    dimension="account",
                    key=hashed_key(policy, "account", normalized),
                    limit=settings.rate_limit_register_account_limit,
                    window_seconds=settings.rate_limit_register_account_window_seconds,
                    message=message,
                )
            )
        return rules

    if policy == "installation_manage":
        rules = [
            RateLimitRule(
                policy=policy,
                dimension="ip",
                key=ip_key,
                limit=settings.rate_limit_install_ip_limit,
                window_seconds=settings.rate_limit_install_ip_window_seconds,
                message=message,
            )
        ]
        if user_id:
            rules.append(
                RateLimitRule(
                    policy=policy,
                    dimension="user",
                    key=hashed_key(policy, "user", user_id),
                    limit=settings.rate_limit_install_user_limit,
                    window_seconds=settings.rate_limit_install_user_window_seconds,
                    message=message,
                )
            )
        return rules

    raise ValueError(f"unknown rate-limit policy: {policy}")


@lru_cache(maxsize=32)
def parse_trusted_proxies(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Parse comma-separated IPs/CIDRs. Invalid entries are ignored."""
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in raw.split(","):
        text = entry.strip()
        if not text:
            continue
        try:
            networks.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _is_trusted(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(ip.version == network.version and ip in network for network in networks)


def resolve_client_ip(
    peer_host: str | None,
    forwarded_for: str | None,
    trusted_proxies: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> str:
    """Resolve the client IP without trusting arbitrary proxy headers.

    The direct peer is used unless it is a configured trusted proxy. When it
    is, X-Forwarded-For is read right to left and the first untrusted hop is
    the client. If the header is missing, too long, or contains any invalid
    hop, the chain is ignored and the direct peer is used.
    """
    peer = _parse_ip(peer_host)
    if peer is None:
        return "unknown"
    if not trusted_proxies or not _is_trusted(peer, trusted_proxies):
        return str(peer)
    header = (forwarded_for or "").strip()
    if not header or len(header) > _MAX_FORWARDED_FOR_LENGTH:
        return str(peer)
    hops = [part.strip() for part in header.split(",")]
    if not hops or any(not hop for hop in hops):
        return str(peer)
    for hop in reversed(hops):
        ip = _parse_ip(hop)
        if ip is None:
            return str(peer)
        if not _is_trusted(ip, trusted_proxies):
            return str(ip)
    return str(peer)


def _default_redis_provider() -> object | None:
    from codescope.infrastructure.redis import get_redis

    try:
        return get_redis()
    except RuntimeError:
        return None


class RateLimiter:
    """Check and increment Redis fixed-window counters for rules."""

    def __init__(
        self,
        settings: Settings,
        redis_provider: Callable[[], object | None] | None = None,
    ) -> None:
        self._settings = settings
        self._redis_provider = redis_provider or _default_redis_provider

    async def check(self, rules: Sequence[RateLimitRule]) -> None:
        """Allow the request, or raise RateLimitExceededError.

        Fails open (allows the request) when rate limiting is disabled, when
        Redis is not initialised, or when a Redis call fails.
        """
        if not rules or not self._settings.rate_limit_enabled:
            return

        policy = rules[0].policy
        try:
            redis = self._redis_provider()
        except Exception as exc:  # noqa: BLE001 - limiter must not break requests
            logger.warning(
                "rate_limit.redis_unavailable",
                policy=policy,
                reason="provider_error",
                error_type=type(exc).__name__,
            )
            return
        if redis is None:
            logger.warning(
                "rate_limit.redis_unavailable",
                policy=policy,
                reason="not_initialised",
            )
            return

        for rule in rules:
            try:
                result = await redis.eval(  # type: ignore[attr-defined]
                    _FIXED_WINDOW_LUA, 1, rule.key, int(rule.window_seconds)
                )
                count = int(result[0])
                ttl = int(result[1])
            except Exception as exc:  # noqa: BLE001 - fail open on Redis errors
                logger.warning(
                    "rate_limit.redis_unavailable",
                    policy=rule.policy,
                    reason="redis_error",
                    error_type=type(exc).__name__,
                )
                return
            if count > rule.limit:
                retry_after = ttl if ttl > 0 else rule.window_seconds
                logger.warning(
                    "rate_limit.rejected",
                    policy=rule.policy,
                    dimension=rule.dimension,
                    retry_after=retry_after,
                )
                raise RateLimitExceededError(
                    retry_after=retry_after,
                    message=rule.message,
                )


__all__ = [
    "POLICY_MESSAGES",
    "RateLimitExceededError",
    "RateLimitRule",
    "RateLimiter",
    "build_rules",
    "hashed_key",
    "normalize_account",
    "parse_trusted_proxies",
    "resolve_client_ip",
]
