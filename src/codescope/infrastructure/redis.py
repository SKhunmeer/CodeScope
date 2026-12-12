"""
Redis connection management.

Provides:
- init_redis(): create the connection pool at startup
- close_redis(): close the pool at shutdown
- get_redis(): return the shared pool instance
- check_redis_connectivity(): health/ready probe

No job queue or caching logic is implemented here — that belongs to later milestones.
The redis package is not in Milestone 0 dependencies yet; this module is imported
lazily so the application starts without it and fails gracefully at the
readiness endpoint when Redis is unavailable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from codescope.observability.logging import get_logger

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)

# Module-level singleton — None until init_redis() is called.
_redis_pool: object | None = None   # type: redis.asyncio.Redis at runtime


def init_redis(settings: Settings) -> None:
    """
    Initialise the shared Redis connection pool.
    Call once during application lifespan startup.
    """
    global _redis_pool  # noqa: PLW0603 — intentional module singleton
    try:
        import redis.asyncio as aioredis  # type: ignore[import-untyped]
    except ImportError as exc:
        raise ImportError(
            "The 'redis' package is required for Redis support. "
            "Install it with: uv add redis"
        ) from exc

    _redis_pool = aioredis.from_url(
        settings.redis_url_str,
        max_connections=settings.redis_max_connections,
        decode_responses=False,  # keep bytes; arq requires bytes
        socket_connect_timeout=5,
        socket_timeout=5,
    )
    logger.info("redis.initialised", max_connections=settings.redis_max_connections)


async def close_redis() -> None:
    """
    Close the Redis connection pool.
    Call during application lifespan shutdown.
    """
    global _redis_pool  # noqa: PLW0603
    if _redis_pool is not None:
        await _redis_pool.aclose()  # type: ignore[attr-defined]
        logger.info("redis.closed")
    _redis_pool = None


def get_redis() -> object:
    """
    Return the shared Redis pool.
    Raises RuntimeError if init_redis() has not been called.
    """
    if _redis_pool is None:
        raise RuntimeError(
            "Redis not initialised. "
            "Ensure init_redis() is called during application startup."
        )
    return _redis_pool


async def check_redis_connectivity() -> dict[str, str]:
    """
    Probe Redis connectivity for the /health/ready endpoint.

    Returns a dict with 'status' ('ok' or 'error') and 'detail'.
    Never raises — always returns a result dict.
    """
    if _redis_pool is None:
        return {"status": "error", "detail": "pool not initialised"}
    try:
        pong = await _redis_pool.ping()  # type: ignore[attr-defined]
        from codescope.observability.metrics import set_redis_up

        if pong:
            set_redis_up(True)
            return {"status": "ok", "detail": "connected"}
        set_redis_up(False)
        return {"status": "error", "detail": "ping returned unexpected response"}
    except Exception as exc:
        logger.warning("redis.connectivity_check_failed", error_type=type(exc).__name__)
        from codescope.observability.metrics import set_redis_up

        set_redis_up(False)
        # Return sanitized error — do not expose connection string details
        return {"status": "error", "detail": "connection failed"}
