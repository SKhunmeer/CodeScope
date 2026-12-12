"""Unit tests for GitHub installation token exchange (mocked httpx transport)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
)
from codescope.integrations.github_app.tokens import GitHubInstallationTokenExchanger


def _handler(status: int, body: dict | None = None, headers: dict | None = None):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body or {}, headers=headers or {})

    return handler


def _exchanger(handler) -> GitHubInstallationTokenExchanger:
    transport = httpx.MockTransport(handler)
    return GitHubInstallationTokenExchanger(
        app_jwt="test-jwt",
        api_base_url="https://api.github.com",
        api_version="2022-11-28",
        transport=transport,
    )


def _ok_body(token: str = "ghs_test_token") -> dict:
    expires = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "token": token,
        "expires_at": expires,
        "permissions": {"contents": "read"},
        "repository_selection": "all",
    }


async def test_successful_exchange() -> None:
    result = await _exchanger(_handler(201, _ok_body())).create_installation_access_token(42)
    assert result.token == "ghs_test_token"
    assert result.expires_at.tzinfo is not None
    assert result.permissions == {"contents": "read"}
    assert result.repository_selection == "all"


async def test_success_headers_sent() -> None:
    seen: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("authorization", "")
        seen["accept"] = request.headers.get("accept", "")
        seen["version"] = request.headers.get("x-github-api-version", "")
        seen["url"] = str(request.url)
        return httpx.Response(201, json=_ok_body())

    await _exchanger(handler).create_installation_access_token(7)
    assert seen["authorization"] == "Bearer test-jwt"
    assert seen["accept"] == "application/vnd.github+json"
    assert seen["version"] == "2022-11-28"
    assert seen["url"].endswith("/app/installations/7/access_tokens")


async def test_invalid_installation_404() -> None:
    with pytest.raises(GitHubInstallationNotFoundError):
        await _exchanger(_handler(404, {"message": "Not Found"})).create_installation_access_token(99)


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_failure(status: int) -> None:
    with pytest.raises(GitHubAuthError):
        await _exchanger(_handler(status, {"message": "Bad credentials"})).create_installation_access_token(1)


async def test_rate_limit_429_and_403_with_zero_remaining() -> None:
    with pytest.raises(GitHubRateLimitError):
        await _exchanger(_handler(429, {})).create_installation_access_token(1)
    with pytest.raises(GitHubRateLimitError):
        await _exchanger(_handler(403, {}, headers={"x-ratelimit-remaining": "0"})).create_installation_access_token(1)


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_transient_server_errors(status: int) -> None:
    with pytest.raises(GitHubTransientError):
        await _exchanger(_handler(status, {})).create_installation_access_token(1)


async def test_network_timeout_is_transient() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(GitHubTransientError):
        await _exchanger(handler).create_installation_access_token(1)


async def test_network_error_is_transient() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(GitHubTransientError):
        await _exchanger(handler).create_installation_access_token(1)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"token": "x"},
        {"expires_at": "2099-01-01T00:00:00Z"},
        {"token": "", "expires_at": "2099-01-01T00:00:00Z"},
        {"token": "x", "expires_at": "not-a-date"},
    ],
)
async def test_malformed_success_responses(body: dict) -> None:
    with pytest.raises(GitHubTransientError):
        await _exchanger(_handler(201, body)).create_installation_access_token(1)


async def test_unexpected_status_is_transient() -> None:
    with pytest.raises(GitHubTransientError):
        await _exchanger(_handler(200, _ok_body())).create_installation_access_token(1)


@pytest.mark.parametrize("bad_id", [0, -5])
async def test_nonpositive_installation_id_rejected(bad_id: int) -> None:
    with pytest.raises(GitHubAppConfigError):
        await _exchanger(_handler(201, _ok_body())).create_installation_access_token(bad_id)
