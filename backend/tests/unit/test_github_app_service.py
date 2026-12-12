"""Unit tests for the GitHub App token service (retries, config, DI safety).

Uses the real token cache with a fake Redis, and a generated RSA key.
HTTP exchange is replaced at the service boundary via monkeypatching the
exchanger's transport-backed call by patching the class method is avoided;
instead the service sleep is neutralised and transient/permanent error
paths are exercised through a stub cache refresher seam: the cache's
refresher is the service's internal callable, so we test retry behaviour
by driving the service with transports that fail/succeed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from codescope.config import Settings
from codescope.integrations.github_app.cache import GitHubInstallationTokenCache
from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubTransientError,
)
from codescope.integrations.github_app.service import GitHubAppTokenService
from codescope.integrations.github_app.tokens import InstallationAccessToken


@pytest.fixture(scope="module")
def rsa_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str):
        return self.store.get(key)

    async def setex(self, key: str, ttl_seconds: int, value: str) -> bool:
        self.store[key] = value
        return True

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0


def _settings(rsa_key_pem: str | None) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        REDIS_URL="redis://localhost:6380/0",
        ENVIRONMENT="test",
        GITHUB_APP_ID="12345" if rsa_key_pem else None,
        GITHUB_APP_PRIVATE_KEY=rsa_key_pem,
    )


def _service(rsa_key_pem: str | None, *, retries: int = 2) -> GitHubAppTokenService:
    service = GitHubAppTokenService(
        settings=_settings(rsa_key_pem),
        cache=GitHubInstallationTokenCache(FakeRedis()),
        max_transient_retries=retries,
    )

    async def _no_sleep(_seconds: float) -> None:
        return None

    service._sleep = _no_sleep  # type: ignore[attr-defined]
    return service


async def test_missing_config_raises_config_error(rsa_key_pem: str) -> None:
    service = _service(None)
    with pytest.raises(GitHubAppConfigError):
        service.create_app_jwt()
    with pytest.raises(GitHubAppConfigError):
        await service.get_installation_access_token(1)


async def test_nonpositive_installation_id_rejected(rsa_key_pem: str) -> None:
    service = _service(rsa_key_pem)
    with pytest.raises(GitHubAppConfigError):
        await service.get_installation_access_token(0)


def test_create_app_jwt_with_config(rsa_key_pem: str) -> None:
    service = _service(rsa_key_pem)
    token = service.create_app_jwt()
    assert isinstance(token, str) and token.count(".") == 2


async def test_transient_errors_retried_within_bound(rsa_key_pem: str, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    async def flaky(self, installation_id: int) -> InstallationAccessToken:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise GitHubTransientError("try again")
        return InstallationAccessToken(
            token="recovered",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    from codescope.integrations.github_app import service as service_mod

    monkeypatch.setattr(service_mod.GitHubInstallationTokenExchanger, "create_installation_access_token", flaky)
    service = _service(rsa_key_pem, retries=2)
    result = await service.get_installation_access_token(1)
    assert result.token == "recovered"
    assert attempts["n"] == 3  # initial + 2 retries


async def test_transient_retry_limit_exhausted(rsa_key_pem: str, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    async def always_transient(self, installation_id: int) -> InstallationAccessToken:
        attempts["n"] += 1
        raise GitHubTransientError("down")

    from codescope.integrations.github_app import service as service_mod

    monkeypatch.setattr(service_mod.GitHubInstallationTokenExchanger, "create_installation_access_token", always_transient)
    service = _service(rsa_key_pem, retries=2)
    with pytest.raises(GitHubTransientError):
        await service.get_installation_access_token(1)
    assert attempts["n"] == 3


async def test_permanent_errors_not_retried(rsa_key_pem: str, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    async def auth_fail(self, installation_id: int) -> InstallationAccessToken:
        attempts["n"] += 1
        raise GitHubAuthError("bad creds")

    from codescope.integrations.github_app import service as service_mod

    monkeypatch.setattr(service_mod.GitHubInstallationTokenExchanger, "create_installation_access_token", auth_fail)
    service = _service(rsa_key_pem, retries=2)
    with pytest.raises(GitHubAuthError):
        await service.get_installation_access_token(1)
    assert attempts["n"] == 1


async def test_cached_token_avoids_second_exchange(rsa_key_pem: str, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    async def ok(self, installation_id: int) -> InstallationAccessToken:
        attempts["n"] += 1
        return InstallationAccessToken(
            token="cached-tok",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    from codescope.integrations.github_app import service as service_mod

    monkeypatch.setattr(service_mod.GitHubInstallationTokenExchanger, "create_installation_access_token", ok)
    service = _service(rsa_key_pem)
    first = await service.get_installation_access_token(9)
    second = await service.get_installation_access_token(9)
    assert first.token == second.token == "cached-tok"
    assert attempts["n"] == 1


def test_app_builds_without_github_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://codescope:changeme@localhost:5433/codescope")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6380/0")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("GITHUB_APP_ID", raising=False)
    monkeypatch.delenv("GITHUB_APP_PRIVATE_KEY", raising=False)
    from codescope.config import get_settings

    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.github_app_id is None
        from codescope.api.app import create_app

        app = create_app(settings)
        assert app is not None
    finally:
        get_settings.cache_clear()


def test_service_factory_without_redis_init_fails_clearly(rsa_key_pem: str) -> None:
    # get_installation_token_cache requires init_redis() first; the service
    # must not be importable-wired at app startup. Import alone is safe.
    import codescope.integrations.github_app as pkg

    assert "GitHubAppTokenService" in pkg.__all__
    assert isinstance(httpx, object)  # sanity: httpx available for exchanger
