"""Task 8: rate limiting unit and endpoint tests.

Deterministic in-memory Redis double for window/retry logic. Real Redis
concurrency and multi-instance tests live in
tests/integration/test_rate_limiting_redis.py.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.api.app import create_app
from codescope.config import Settings
from codescope.infrastructure.database.engine import get_async_session
from codescope.infrastructure.database.models import (
    Base,
    GitHubInstallation,
    Organization,
    OrganizationMembership,
    User,
)
from codescope.integrations.github.api_client import GitHubInstallationDetails, GitHubRepositoryData
from codescope.integrations.github.webhook_signature import compute_signature
from codescope.services.dashboard_auth import hash_password
from codescope.services.github_installations import GitHubInstallationService
from codescope.services.github_repo_sync import RepositorySyncService
from codescope.services.rate_limiting import (
    RateLimitExceededError,
    RateLimitRule,
    RateLimiter,
    build_rules,
    parse_trusted_proxies,
    resolve_client_ip,
)

pytest.importorskip("aiosqlite")

SECRET = "test-session-secret-value"
WEBHOOK_SECRET = "test-webhook-secret"
PASSWORD = "correct-horse-battery"


class FakeRateLimitRedis:
    """Atomic fixed-window Redis double with an injectable clock."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now
        self.store: dict[str, list[float]] = {}
        self.calls = 0
        self.fail = False

    async def eval(self, script: str, numkeys: int, key: str, window_seconds: int):
        self.calls += 1
        if self.fail:
            raise ConnectionError("redis down")
        entry = self.store.get(key)
        if entry is None or entry[1] <= self.now:
            entry = [0.0, self.now + float(window_seconds)]
        entry[0] += 1
        self.store[key] = entry
        ttl = max(1, int(entry[1] - self.now))
        return [int(entry[0]), ttl]


def _settings(**overrides) -> Settings:
    data = dict(
        database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        redis_url="redis://localhost:6380/0",
        environment="test",
        log_format="console",
        dashboard_session_secret=SECRET,
    )
    data.update(overrides)
    return Settings(**data)


def _rule(limit: int, window: int, key: str = "codescope:ratelimit:test:key") -> RateLimitRule:
    return RateLimitRule(
        policy="login",
        dimension="ip",
        key=key,
        limit=limit,
        window_seconds=window,
        message="Too many login attempts. Try again later.",
    )


# --------------------------------------------------------------------- #
# RateLimiter core
# --------------------------------------------------------------------- #


async def test_within_limit_then_exceeded_with_retry_after():
    settings = _settings()
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)
    rule = _rule(limit=2, window=60)

    await limiter.check([rule])
    await limiter.check([rule])
    with pytest.raises(RateLimitExceededError) as exc_info:
        await limiter.check([rule])
    assert exc_info.value.retry_after == 60
    assert "Too many login attempts" in exc_info.value.message

    fake.now = 15.0
    with pytest.raises(RateLimitExceededError) as exc_info:
        await limiter.check([rule])
    assert exc_info.value.retry_after == 45


async def test_window_expiration_allows_again():
    settings = _settings()
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)
    rule = _rule(limit=1, window=10)

    await limiter.check([rule])
    with pytest.raises(RateLimitExceededError):
        await limiter.check([rule])

    fake.now = 10.0
    await limiter.check([rule])
    assert fake.store[rule.key][0] == 1


async def test_concurrent_requests_are_atomic_in_backend():
    settings = _settings()
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)
    rule = _rule(limit=10, window=60)

    results = await asyncio.gather(
        *(limiter.check([rule]) for _ in range(50)), return_exceptions=True
    )
    allowed = sum(1 for r in results if r is None)
    rejected = sum(1 for r in results if isinstance(r, RateLimitExceededError))
    assert allowed == 10
    assert rejected == 40
    assert fake.store[rule.key][0] == 50


async def test_multiple_limiter_instances_share_redis_state():
    settings = _settings()
    shared = FakeRateLimitRedis()
    first = RateLimiter(settings, redis_provider=lambda: shared)
    second = RateLimiter(settings, redis_provider=lambda: shared)
    rule = _rule(limit=3, window=60)

    await first.check([rule])
    await second.check([rule])
    await first.check([rule])
    with pytest.raises(RateLimitExceededError):
        await second.check([rule])


async def test_redis_unavailable_fails_open():
    settings = _settings()
    rule = _rule(limit=1, window=60)

    # No pool initialised.
    no_pool = RateLimiter(settings, redis_provider=lambda: None)
    await no_pool.check([rule])
    await no_pool.check([rule])

    # Provider raises.
    def bad_provider():
        raise ConnectionError("cannot connect")

    await RateLimiter(settings, redis_provider=bad_provider).check([rule])

    # Redis command raises.
    failing = FakeRateLimitRedis()
    failing.fail = True
    limiter = RateLimiter(settings, redis_provider=lambda: failing)
    await limiter.check([rule])
    await limiter.check([rule])


async def test_disabled_rate_limit_skips_redis():
    settings = _settings(rate_limit_enabled=False)
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)
    rule = _rule(limit=1, window=60)
    for _ in range(5):
        await limiter.check([rule])
    assert fake.calls == 0


# --------------------------------------------------------------------- #
# Policies, key privacy, identifier normalization
# --------------------------------------------------------------------- #


def test_build_rules_hashes_identifiers_and_normalizes_account():
    settings = _settings()
    rules = build_rules(
        settings,
        "login",
        client_ip="203.0.113.7",
        account="  User@Example.COM ",
    )
    assert [r.dimension for r in rules] == ["ip", "account"]
    for rule in rules:
        assert "203.0.113.7" not in rule.key
        assert "user@example.com" not in rule.key.lower()
    # Same normalized account yields the same key for a different casing.
    rules2 = build_rules(settings, "login", client_ip="198.51.100.1", account="user@example.com")
    assert rules[1].key == rules2[1].key
    assert rules[0].key != rules2[0].key


def test_register_and_installation_policies_have_expected_rules():
    settings = _settings()
    reg = build_rules(settings, "register", client_ip="203.0.113.7", account="a@b.com")
    assert [r.dimension for r in reg] == ["ip", "account"]
    inst = build_rules(
        settings,
        "installation_manage",
        client_ip="203.0.113.7",
        user_id=str(uuid.uuid4()),
    )
    assert [r.dimension for r in inst] == ["ip", "user"]
    assert all("203.0.113.7" not in r.key for r in (*reg, *inst))


async def test_no_raw_identifiers_stored_in_redis_keys():
    settings = _settings()
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)
    rules = build_rules(
        settings,
        "login",
        client_ip="203.0.113.7",
        account="User@Example.com",
    )
    await limiter.check(rules)
    stored = list(fake.store.keys())
    assert stored
    for key in stored:
        assert "203.0.113.7" not in key
        assert "user@example.com" not in key.lower()
    # Only hashes plus stable policy/dimension names appear.
    assert all(key.startswith("codescope:ratelimit:login:") for key in stored)


def test_invalid_trusted_proxy_setting_rejected():
    with pytest.raises(ValidationError):
        _settings(rate_limit_trusted_proxies="not-a-cidr")


# --------------------------------------------------------------------- #
# Client IP resolution behind proxies
# --------------------------------------------------------------------- #


def test_untrusted_peer_ignores_forwarded_for():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    assert resolve_client_ip("203.0.113.50", "1.2.3.4", trusted) == "203.0.113.50"


def test_no_trusted_proxies_means_header_never_trusted():
    assert resolve_client_ip("203.0.113.50", "1.2.3.4", ()) == "203.0.113.50"


def test_trusted_proxy_uses_rightmost_untrusted_hop():
    trusted = parse_trusted_proxies("10.0.0.0/8,192.168.1.10")
    header = "198.51.100.9, 203.0.113.7, 192.168.1.10"
    # Direct peer is trusted; right-to-left skips trusted hops and trusts the
    # first untrusted hop, so a spoofed leftmost entry is ignored.
    assert resolve_client_ip("10.0.0.5", header, trusted) == "203.0.113.7"


def test_malformed_forwarded_for_falls_back_to_peer():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    for header in (
        "not-an-ip",
        "203.0.113.7, garbage",
        "203.0.113.7,",
        ",203.0.113.7",
        "203.0.113.7:1234",
        "1" * 9000,
    ):
        assert resolve_client_ip("10.0.0.5", header, trusted) == "10.0.0.5"


def test_all_trusted_hops_fall_back_to_peer():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    assert resolve_client_ip("10.0.0.5", "10.1.2.3, 10.4.5.6", trusted) == "10.0.0.5"


def test_missing_peer_and_ipv6_normalization():
    trusted = parse_trusted_proxies("10.0.0.0/8")
    assert resolve_client_ip(None, "203.0.113.7", trusted) == "unknown"
    assert resolve_client_ip("2001:0db8::0001", None, trusted) == "2001:db8::1"
    assert resolve_client_ip("10.0.0.5", "2001:0db8::0002", trusted) == "2001:db8::2"


# --------------------------------------------------------------------- #
# Endpoint integration (SQLite + fake Redis)
# --------------------------------------------------------------------- #


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


class _FakeGitHubClient:
    async def get_installation(self, github_installation_id: int) -> GitHubInstallationDetails:
        return GitHubInstallationDetails(
            github_installation_id=github_installation_id,
            account_login="acme",
            account_type="Organization",
        )

    async def list_repositories(self, github_installation_id: int) -> list[GitHubRepositoryData]:
        return [
            GitHubRepositoryData(
                github_repository_id=1001,
                name="repo",
                full_name="acme/repo",
                default_branch="main",
                is_private=False,
            )
        ]

    async def aclose(self) -> None:
        return None


class _StubTokenService:
    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        return None


def _fake_github_services():
    stub = _StubTokenService()
    install = GitHubInstallationService(stub, client_factory=lambda token: _FakeGitHubClient())  # type: ignore[arg-type]
    sync = RepositorySyncService(stub, install, client_factory=lambda token: _FakeGitHubClient())  # type: ignore[arg-type]
    return install, sync


def _client(session_factory, settings: Settings, fake_redis: FakeRateLimitRedis) -> TestClient:
    app = create_app(settings)
    app.state.rate_limiter = RateLimiter(settings, redis_provider=lambda: fake_redis)
    install, sync = _fake_github_services()
    app.state.github_installation_service = install
    app.state.github_repository_sync_service = sync

    async def override_session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_async_session] = override_session
    return TestClient(app, raise_server_exceptions=False)


async def _seed_user(factory, role: str = "OWNER"):
    async with factory() as s:
        org = Organization(name="Acme", slug=f"acme-{uuid.uuid4().hex[:6]}", status="active")
        s.add(org)
        await s.flush()
        user = User(
            email=f"{role.lower()}@example.com",
            display_name=role.title(),
            account_status="active",
            password_hash=hash_password(PASSWORD),
        )
        s.add(user)
        await s.flush()
        s.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role=role, status="active"))
        await s.commit()
        return org.id, user.email


async def test_login_rate_limit_returns_429_envelope_and_retry_after(session_factory):
    settings = _settings(
        rate_limit_login_ip_limit=100,
        rate_limit_login_account_limit=2,
        rate_limit_login_account_window_seconds=120,
    )
    fake = FakeRateLimitRedis()
    client = _client(session_factory, settings, fake)
    await _seed_user(session_factory)

    for _ in range(2):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "wrong-password"},
        )
        assert res.status_code == 401

    res = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "wrong-password"},
    )
    assert res.status_code == 429
    assert res.headers.get("retry-after") == "120"
    body = res.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["message"] == "Too many login attempts. Try again later."

    fake.now = 20.0
    res = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "wrong-password"},
    )
    assert res.status_code == 429
    assert res.headers.get("retry-after") == "100"


async def test_login_limit_does_not_reveal_account_existence(session_factory):
    settings = _settings(
        rate_limit_login_ip_limit=100,
        rate_limit_login_account_limit=1,
        rate_limit_login_account_window_seconds=60,
    )
    await _seed_user(session_factory)

    fake_existing = FakeRateLimitRedis()
    client_existing = _client(session_factory, settings, fake_existing)
    for _ in range(2):
        res_existing = client_existing.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "wrong-password"},
        )

    fake_unknown = FakeRateLimitRedis()
    client_unknown = _client(session_factory, settings, fake_unknown)
    for _ in range(2):
        res_unknown = client_unknown.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password"},
        )

    assert res_existing.status_code == res_unknown.status_code == 429
    assert res_existing.json() == res_unknown.json()
    assert res_existing.headers.get("retry-after") == res_unknown.headers.get("retry-after")


async def test_login_ip_limit_and_account_limit_work_independently():
    settings = _settings(
        rate_limit_login_ip_limit=3,
        rate_limit_login_ip_window_seconds=60,
        rate_limit_login_account_limit=1,
        rate_limit_login_account_window_seconds=60,
    )
    fake = FakeRateLimitRedis()
    limiter = RateLimiter(settings, redis_provider=lambda: fake)

    # Same account from two different IPs: account limit rejects the second.
    first = build_rules(settings, "login", client_ip="203.0.113.1", account="a@example.com")
    second = build_rules(settings, "login", client_ip="203.0.113.2", account="A@Example.com")
    await limiter.check(first)
    with pytest.raises(RateLimitExceededError):
        await limiter.check(second)

    # Same IP with different accounts: IP rule rejects the second even when
    # the account limit is generous.
    ip_settings = _settings(
        rate_limit_login_ip_limit=1,
        rate_limit_login_ip_window_seconds=60,
        rate_limit_login_account_limit=10,
        rate_limit_login_account_window_seconds=60,
    )
    fake2 = FakeRateLimitRedis()
    limiter2 = RateLimiter(ip_settings, redis_provider=lambda: fake2)
    await limiter2.check(build_rules(ip_settings, "login", client_ip="203.0.113.9", account="one@example.com"))
    with pytest.raises(RateLimitExceededError):
        await limiter2.check(build_rules(ip_settings, "login", client_ip="203.0.113.9", account="two@example.com"))


async def test_register_rate_limit_returns_429(session_factory):
    settings = _settings(
        rate_limit_register_ip_limit=100,
        rate_limit_register_account_limit=1,
        rate_limit_register_account_window_seconds=60,
    )
    fake = FakeRateLimitRedis()
    client = _client(session_factory, settings, fake)

    payload = {"email": "new@example.com", "password": "correct-horse-battery"}
    assert client.post("/api/v1/auth/register", json=payload).status_code == 200
    csrf = client.cookies.get("codescope_csrf")
    assert csrf

    # Second attempt with the same normalized email is limited before the
    # duplicate-email check, so it does not leak whether the account exists.
    res = client.post(
        "/api/v1/auth/register",
        json={**payload, "email": "NEW@Example.com"},
        headers={"x-csrf-token": csrf},
    )
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "RATE_LIMITED"
    assert res.headers.get("retry-after") == "60"


async def test_installation_associate_and_sync_are_rate_limited(session_factory):
    settings = _settings(
        rate_limit_install_ip_limit=100,
        rate_limit_install_user_limit=2,
        rate_limit_install_user_window_seconds=60,
    )
    fake = FakeRateLimitRedis()
    client = _client(session_factory, settings, fake)
    org_id, email = await _seed_user(session_factory)

    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200
    csrf = client.cookies.get("codescope_csrf")
    assert csrf

    assoc = client.post(
        f"/api/v1/organizations/{org_id}/installations",
        json={"github_installation_id": 777},
        headers={"x-csrf-token": csrf},
    )
    assert assoc.status_code == 200, assoc.text
    row_id = assoc.json()["id"]

    # Second installation write is allowed.
    sync1 = client.post(
        f"/api/v1/organizations/{org_id}/installations/{row_id}/sync",
        headers={"x-csrf-token": csrf},
    )
    assert sync1.status_code == 200, sync1.text

    # Third write in the window is rejected with Retry-After.
    sync2 = client.post(
        f"/api/v1/organizations/{org_id}/installations/{row_id}/sync",
        headers={"x-csrf-token": csrf},
    )
    assert sync2.status_code == 429
    assert sync2.json()["error"]["code"] == "RATE_LIMITED"
    assert sync2.headers.get("retry-after") == "60"


async def test_webhook_endpoint_is_not_rate_limited(session_factory):
    settings = _settings(
        github_webhook_secret=WEBHOOK_SECRET,
        rate_limit_login_ip_limit=1,
        rate_limit_login_ip_window_seconds=60,
    )
    fake = FakeRateLimitRedis()
    client = _client(session_factory, settings, fake)

    # Exhaust the login IP limit.
    assert client.post(
        "/api/v1/auth/login", json={"email": "a@example.com", "password": "wrong"}
    ).status_code == 401
    limited = client.post(
        "/api/v1/auth/login", json={"email": "b@example.com", "password": "wrong"}
    )
    assert limited.status_code == 429
    keys_before = set(fake.store)

    raw = json.dumps(
        {"action": "created", "installation": {"id": 123, "account": {"login": "acme"}}}
    ).encode()
    headers = {
        "X-Hub-Signature-256": compute_signature(WEBHOOK_SECRET, raw),
        "X-GitHub-Delivery": "delivery-rate-limit-1",
        "X-GitHub-Event": "installation",
        "Content-Type": "application/json",
    }
    res = client.post("/webhooks/github", content=raw, headers=headers)
    assert res.status_code == 202, res.text

    # Webhook delivery did not touch or add rate-limit counters.
    assert set(fake.store) == keys_before
    assert all(key.startswith("codescope:ratelimit:login:") for key in fake.store)


async def test_login_not_rate_limited_when_disabled(session_factory):
    settings = _settings(
        rate_limit_enabled=False,
        rate_limit_login_ip_limit=1,
        rate_limit_login_account_limit=1,
    )
    fake = FakeRateLimitRedis()
    client = _client(session_factory, settings, fake)
    for _ in range(5):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
        )
        assert res.status_code == 401
    assert fake.calls == 0
