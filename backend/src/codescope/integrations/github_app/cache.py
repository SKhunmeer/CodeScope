"""Redis-backed cache for GitHub App installation access tokens (no JWT/private key caching)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from codescope.integrations.github_app.tokens import InstallationAccessToken
from codescope.observability.logging import get_logger

logger = get_logger(__name__)

# Refresh this many seconds before the token actually expires.
_EXPIRY_SKEW_SECONDS = 120
# Minimum Redis TTL so keys do not linger without value.
_MIN_TTL_SECONDS = 30
# Max seconds a non-owner waits for an in-flight refresh (bounded lifetime).
# Must exceed worst-case refresh time: 3 attempts x 15s HTTP timeout + backoff.
_REFRESH_WAIT_TIMEOUT_SECONDS = 60.0


def _cache_key(installation_id: int) -> str:
    return f"codescope:ghapp:inst_token:{installation_id}"


@dataclass(slots=True)
class _InFlight:
    event: asyncio.Event
    token: InstallationAccessToken | None = None
    error: BaseException | None = None


class GitHubInstallationTokenCache:
    """
    Cache installation tokens in Redis with a TTL shorter than token expiry.

    Uses an in-process lock per installation to reduce concurrent refresh storms
    within a single worker; cross-worker coordination is best-effort (Redis + TTL).
    """

    def __init__(self, redis_client: object, *, refresh_wait_timeout_seconds: float = _REFRESH_WAIT_TIMEOUT_SECONDS) -> None:
        self._redis = redis_client
        self._refresh_wait_timeout_seconds = refresh_wait_timeout_seconds
        self._inflight: dict[int, _InFlight] = {}
        self._inflight_lock = asyncio.Lock()

    async def get(self, installation_id: int) -> InstallationAccessToken | None:
        key = _cache_key(installation_id)
        try:
            raw = await self._redis.get(key)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.warning("github.token_cache_get_failed", error_type=type(exc).__name__)
            return None
        if raw is None:
            return None
        try:
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            payload = json.loads(raw)
            token = payload["token"]
            if not isinstance(token, str) or not token:
                raise ValueError("cached token missing or empty")
            expires_at = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
        except Exception as exc:  # noqa: BLE001
            logger.warning("github.token_cache_invalid_entry", error_type=type(exc).__name__)
            try:
                await self._redis.delete(key)  # type: ignore[attr-defined]
            except Exception:
                pass
            return None
        # If already expired or too close to expiry, treat as miss
        if expires_at <= datetime.now(UTC) + timedelta(seconds=_EXPIRY_SKEW_SECONDS):
            try:
                await self._redis.delete(key)  # type: ignore[attr-defined]
            except Exception:
                pass
            return None
        return InstallationAccessToken(
            token=token,
            expires_at=expires_at,
            permissions=payload.get("permissions"),
            repository_selection=payload.get("repository_selection"),
        )

    async def set(self, installation_id: int, value: InstallationAccessToken) -> None:
        expires_at = value.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        now = datetime.now(UTC)
        ttl_seconds = int((expires_at - now).total_seconds()) - _EXPIRY_SKEW_SECONDS
        if ttl_seconds < _MIN_TTL_SECONDS:
            logger.debug("github.token_cache_skip_short_ttl", installation_id=installation_id)
            return
        payload = {
            "token": value.token,
            "expires_at": expires_at.isoformat(),
            "permissions": value.permissions,
            "repository_selection": value.repository_selection,
        }
        key = _cache_key(installation_id)
        try:
            await self._redis.setex(key, ttl_seconds, json.dumps(payload))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.warning("github.token_cache_set_failed", error_type=type(exc).__name__)

    async def invalidate(self, installation_id: int) -> None:
        try:
            await self._redis.delete(_cache_key(installation_id))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.warning("github.token_cache_delete_failed", error_type=type(exc).__name__)

    async def get_or_refresh(
        self,
        installation_id: int,
        refresher,
    ) -> InstallationAccessToken:
        """
        Return cached token or refresh via `refresher()` (async callable).

        Prevents thundering herd per-process with an asyncio.Event barrier.
        """
        cached = await self.get(installation_id)
        if cached is not None:
            return cached

        async with self._inflight_lock:
            inflight = self._inflight.get(installation_id)
            if inflight is None:
                inflight = _InFlight(event=asyncio.Event())
                self._inflight[installation_id] = inflight
                is_owner = True
            else:
                is_owner = False

        if not is_owner:
            try:
                await asyncio.wait_for(inflight.event.wait(), timeout=self._refresh_wait_timeout_seconds)
            except TimeoutError:
                raise TimeoutError("timed out waiting for installation token refresh") from None
            if inflight.error is not None:
                raise inflight.error
            assert inflight.token is not None
            return inflight.token

        # Re-check the cache: another caller may have refreshed while we
        # were acquiring ownership (the first check raced with completion).
        cached_after_lock = await self.get(installation_id)
        if cached_after_lock is not None:
            inflight.token = cached_after_lock
            inflight.event.set()
            async with self._inflight_lock:
                self._inflight.pop(installation_id, None)
            return cached_after_lock

        try:
            token = await refresher()
            await self.set(installation_id, token)
            inflight.token = token
            inflight.error = None
            return token
        except BaseException as exc:  # noqa: BLE001
            inflight.error = exc
            raise
        finally:
            inflight.event.set()
            async with self._inflight_lock:
                self._inflight.pop(installation_id, None)


_installation_token_cache: GitHubInstallationTokenCache | None = None


def get_installation_token_cache() -> GitHubInstallationTokenCache:
    from codescope.infrastructure.redis import get_redis

    r = get_redis()
    global _installation_token_cache  # noqa: PLW0603
    # Rebuild if the Redis pool was re-initialised (stale client otherwise).
    if _installation_token_cache is None or _installation_token_cache._redis is not r:
        _installation_token_cache = GitHubInstallationTokenCache(r)
    return _installation_token_cache


def reset_installation_token_cache() -> None:
    global _installation_token_cache  # noqa: PLW0603
    _installation_token_cache = None