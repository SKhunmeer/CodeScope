"""Task 8: real Redis integration tests for distributed rate limiting.

Requires a reachable Redis at TEST_REDIS_URL or REDIS_URL. Tests use unique
key names under the production prefix and delete only those keys.

Also includes a deterministic fail-open test against an unreachable Redis
address (does not require a running Redis).
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
import redis.asyncio as aioredis

from codescope.config import Settings
from codescope.services.rate_limiting import (
    RateLimitExceededError,
    RateLimitRule,
    RateLimiter,
)

pytestmark = pytest.mark.integration


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        redis_url=os.getenv("TEST_REDIS_URL") or os.getenv("REDIS_URL") or "redis://localhost:6380/0",
        environment="test",
        log_format="console",
    )
    data.update(overrides)
    return Settings(**data)


def _unique_key(tag: str) -> str:
    return f"codescope:ratelimit:test-{uuid.uuid4().hex}:{tag}"


async def _connect(
    url: str,
    *,
    socket_timeout: float = 5.0,
    socket_connect_timeout: float = 5.0,
):
    client = aioredis.from_url(
        url,
        decode_responses=False,
        socket_timeout=socket_timeout,
        socket_connect_timeout=socket_connect_timeout,
    )
    return client


@pytest.fixture
async def redis_url():
    url = os.getenv("TEST_REDIS_URL") or os.getenv("REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL or REDIS_URL not set for Redis integration tests")
    client = await _connect(url, socket_timeout=1.0, socket_connect_timeout=1.0)
    try:
        pong = await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip(f"Redis not reachable at configured URL")
    await client.aclose()
    if not pong:
        pytest.skip("Redis ping failed")
    return url


@pytest.fixture
async def redis_client(redis_url):
    client = await _connect(redis_url)
    yield client
    await client.aclose()


async def test_real_redis_limit_exceeded_and_key_has_ttl(redis_url, redis_client):
    settings = _settings()
    limiter = RateLimiter(settings, redis_provider=lambda: redis_client)
    key = _unique_key("basic")
    rule = RateLimitRule(
        policy="login",
        dimension="ip",
        key=key,
        limit=2,
        window_seconds=60,
        message="Too many login attempts. Try again later.",
    )
    try:
        await limiter.check([rule])
        await limiter.check([rule])
        with pytest.raises(RateLimitExceededError) as exc_info:
            await limiter.check([rule])
        assert 1 <= exc_info.value.retry_after <= 60
        assert await redis_client.get(key) == b"3"
        ttl = await redis_client.ttl(key)
        assert 0 < ttl <= 60
        assert "203.0.113.7" not in key
    finally:
        await redis_client.delete(key)


async def test_real_redis_concurrent_requests_are_atomic(redis_url, redis_client):
    settings = _settings()
    limiter = RateLimiter(settings, redis_provider=lambda: redis_client)
    key = _unique_key("concurrent")
    rule = RateLimitRule(
        policy="login",
        dimension="ip",
        key=key,
        limit=10,
        window_seconds=60,
        message="Too many login attempts. Try again later.",
    )
    try:
        results = await asyncio.gather(
            *(limiter.check([rule]) for _ in range(100)), return_exceptions=True
        )
        allowed = sum(1 for r in results if r is None)
        rejected = sum(1 for r in results if isinstance(r, RateLimitExceededError))
        assert allowed == 10
        assert rejected == 90
        # Every attempt was counted atomically; no lost updates.
        assert await redis_client.get(key) == b"100"
        retry_values = {
            r.retry_after for r in results if isinstance(r, RateLimitExceededError)
        }
        assert retry_values and all(1 <= value <= 60 for value in retry_values)
    finally:
        await redis_client.delete(key)


async def test_two_api_instances_share_redis_state(redis_url):
    settings = _settings()
    client_a = await _connect(redis_url)
    client_b = await _connect(redis_url)
    limiter_a = RateLimiter(settings, redis_provider=lambda: client_a)
    limiter_b = RateLimiter(settings, redis_provider=lambda: client_b)
    key = _unique_key("multi-instance")
    rule = RateLimitRule(
        policy="login",
        dimension="ip",
        key=key,
        limit=3,
        window_seconds=60,
        message="Too many login attempts. Try again later.",
    )
    try:
        await limiter_a.check([rule])
        await limiter_b.check([rule])
        await limiter_a.check([rule])
        with pytest.raises(RateLimitExceededError):
            await limiter_b.check([rule])
        assert await client_a.get(key) == b"4"
        assert await client_b.get(key) == b"4"
    finally:
        await client_a.delete(key)
        await client_a.aclose()
        await client_b.aclose()


async def test_real_redis_window_expires(redis_url, redis_client):
    settings = _settings()
    limiter = RateLimiter(settings, redis_provider=lambda: redis_client)
    key = _unique_key("expiry")
    rule = RateLimitRule(
        policy="login",
        dimension="ip",
        key=key,
        limit=1,
        window_seconds=1,
        message="Too many login attempts. Try again later.",
    )
    try:
        await limiter.check([rule])
        with pytest.raises(RateLimitExceededError):
            await limiter.check([rule])
        await asyncio.sleep(1.2)
        await limiter.check([rule])
        assert await redis_client.get(key) == b"1"
    finally:
        await redis_client.delete(key)


async def test_unreachable_redis_fails_open():
    settings = _settings()
    client = await _connect(
        "redis://127.0.0.1:1/0", socket_timeout=0.2, socket_connect_timeout=0.2
    )
    limiter = RateLimiter(settings, redis_provider=lambda: client)
    rule = RateLimitRule(
        policy="login",
        dimension="ip",
        key=_unique_key("unreachable"),
        limit=1,
        window_seconds=60,
        message="Too many login attempts. Try again later.",
    )
    try:
        await limiter.check([rule])
        await limiter.check([rule])
    finally:
        await client.aclose()
