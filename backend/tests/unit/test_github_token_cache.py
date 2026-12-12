"""Unit tests for the Redis installation-token cache (fake in-memory Redis)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from codescope.integrations.github_app.cache import GitHubInstallationTokenCache
from codescope.integrations.github_app.tokens import InstallationAccessToken


class FakeRedis:
    """Minimal async Redis double: get/setex/delete with TTL recording."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail_get = False
        self.fail_set = False

    async def get(self, key: str):
        if self.fail_get:
            raise ConnectionError("redis down")
        return self.store.get(key)

    async def setex(self, key: str, ttl_seconds: int, value: str) -> bool:
        if self.fail_set:
            raise ConnectionError("redis down")
        self.store[key] = value
        self.ttls[key] = ttl_seconds
        return True

    async def delete(self, key: str) -> int:
        deleted = 1 if self.store.pop(key, None) is not None else 0
        self.ttls.pop(key, None)
        return deleted


def _token(value: str = "tok-1", *, expires_in_seconds: int = 3600) -> InstallationAccessToken:
    return InstallationAccessToken(
        token=value,
        expires_at=datetime.now(UTC) + timedelta(seconds=expires_in_seconds),
    )


def _cache_key(installation_id: int) -> str:
    return f"codescope:ghapp:inst_token:{installation_id}"


async def test_cache_miss_then_hit_and_ttl_shorter_than_lifetime() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis)
    calls = 0

    async def refresher() -> InstallationAccessToken:
        nonlocal calls
        calls += 1
        return _token()

    first = await cache.get_or_refresh(1, refresher)
    second = await cache.get_or_refresh(1, refresher)
    assert first.token == second.token == "tok-1"
    assert calls == 1
    ttl = redis.ttls[_cache_key(1)]
    assert 0 < ttl < 3600  # strictly shorter than GitHub token lifetime


async def test_get_returns_none_on_miss() -> None:
    cache = GitHubInstallationTokenCache(FakeRedis())
    assert await cache.get(123) is None


async def test_expired_entry_treated_as_miss_and_evicted() -> None:
    redis = FakeRedis()
    payload = {
        "token": "old",
        "expires_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
    }
    redis.store[_cache_key(1)] = json.dumps(payload)
    cache = GitHubInstallationTokenCache(redis)
    assert await cache.get(1) is None
    assert _cache_key(1) not in redis.store


async def test_entry_expiring_within_skew_treated_as_miss() -> None:
    redis = FakeRedis()
    payload = {
        "token": "soon",
        "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
    }
    redis.store[_cache_key(1)] = json.dumps(payload)
    cache = GitHubInstallationTokenCache(redis)
    assert await cache.get(1) is None


async def test_naive_datetime_entry_does_not_crash() -> None:
    redis = FakeRedis()
    payload = {
        "token": "naive",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None).isoformat(),
    }
    redis.store[_cache_key(1)] = json.dumps(payload)
    cache = GitHubInstallationTokenCache(redis)
    result = await cache.get(1)
    assert result is not None and result.token == "naive"


@pytest.mark.parametrize(
    "raw",
    [
        "not-json{{{",
        json.dumps({"expires_at": "2099-01-01T00:00:00+00:00"}),
        json.dumps({"token": "", "expires_at": "2099-01-01T00:00:00+00:00"}),
        json.dumps({"token": "x", "expires_at": "garbage"}),
        json.dumps({"token": "x"}),
    ],
)
async def test_malformed_entries_evicted_and_miss(raw: str) -> None:
    redis = FakeRedis()
    redis.store[_cache_key(1)] = raw
    cache = GitHubInstallationTokenCache(redis)
    assert await cache.get(1) is None
    assert _cache_key(1) not in redis.store


async def test_redis_unavailable_on_get_falls_through_to_refresh() -> None:
    redis = FakeRedis()
    redis.fail_get = True
    cache = GitHubInstallationTokenCache(redis)

    async def refresher() -> InstallationAccessToken:
        return _token("fresh")

    result = await cache.get_or_refresh(1, refresher)
    assert result.token == "fresh"


async def test_redis_unavailable_on_set_still_returns_token() -> None:
    redis = FakeRedis()
    redis.fail_set = True
    cache = GitHubInstallationTokenCache(redis)

    async def refresher() -> InstallationAccessToken:
        return _token("fresh")

    result = await cache.get_or_refresh(1, refresher)
    assert result.token == "fresh"


async def test_installation_isolation() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis)
    await cache.set(1, _token("tok-A"))
    await cache.set(2, _token("tok-B"))
    a = await cache.get(1)
    b = await cache.get(2)
    assert a is not None and a.token == "tok-A"
    assert b is not None and b.token == "tok-B"
    await cache.invalidate(1)
    assert await cache.get(1) is None
    assert await cache.get(2) is not None


async def test_short_lived_token_not_cached() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis)
    await cache.set(1, _token(expires_in_seconds=60))
    assert _cache_key(1) not in redis.store


async def test_bytes_payload_supported() -> None:
    redis = FakeRedis()
    payload = {
        "token": "bytes-tok",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }
    redis.store[_cache_key(1)] = json.dumps(payload).encode("utf-8")  # type: ignore[assignment]
    cache = GitHubInstallationTokenCache(redis)
    result = await cache.get(1)
    assert result is not None and result.token == "bytes-tok"


async def test_concurrent_refresh_runs_refresher_once() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis)
    calls = 0
    release = asyncio.Event()

    async def refresher() -> InstallationAccessToken:
        nonlocal calls
        calls += 1
        await release.wait()
        return _token("shared")

    tasks = [asyncio.create_task(cache.get_or_refresh(1, refresher)) for _ in range(5)]
    await asyncio.sleep(0.05)
    release.set()
    results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
    assert calls == 1
    assert all(r.token == "shared" for r in results)


async def test_concurrent_refresh_propagates_error_to_waiters() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis)
    release = asyncio.Event()

    async def failing() -> InstallationAccessToken:
        await release.wait()
        raise RuntimeError("boom")

    async def delayed_first() -> InstallationAccessToken:
        # Ensure the owner registers its in-flight entry first.
        await asyncio.sleep(0.02)
        return await cache.get_or_refresh(1, failing)

    owner = asyncio.create_task(cache.get_or_refresh(1, failing))
    waiter = asyncio.create_task(delayed_first())
    await asyncio.sleep(0.05)
    release.set()
    results = await asyncio.wait_for(
        asyncio.gather(owner, waiter, return_exceptions=True), timeout=5
    )
    assert all(isinstance(r, RuntimeError) for r in results)


async def test_waiter_times_out_if_refresh_never_completes() -> None:
    redis = FakeRedis()
    cache = GitHubInstallationTokenCache(redis, refresh_wait_timeout_seconds=0.1)
    never = asyncio.Event()

    async def hanging() -> InstallationAccessToken:
        await never.wait()
        return _token()

    async def second_caller() -> InstallationAccessToken:
        await asyncio.sleep(0.02)
        return await cache.get_or_refresh(1, hanging)

    owner = asyncio.create_task(cache.get_or_refresh(1, hanging))
    waiter = asyncio.create_task(second_caller())
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(waiter, timeout=5)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
