"""Unit tests for the GitHub installation API client (mocked httpx transport).

No real token is used. The header check asserts only the scheme prefix,
never a real credential value.
"""

from __future__ import annotations

import httpx
import pytest

from codescope.integrations.github.api_client import GitHubInstallationClient
from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
)


def _client(handler, *, retries: int = 2) -> GitHubInstallationClient:
    async def _no_sleep(_seconds: float) -> None:
        return None

    return GitHubInstallationClient(
        installation_token="test-installation-token",
        api_base_url="https://api.github.com",
        api_version="2022-11-28",
        transport=httpx.MockTransport(handler),
        max_transient_retries=retries,
        sleep=_no_sleep,
    )


def _repo(repo_id: int, name: str = "repo") -> dict:
    return {
        "id": repo_id,
        "name": name,
        "full_name": f"acme/{name}",
        "private": False,
        "default_branch": "main",
    }


async def test_get_installation_success_and_headers() -> None:
    seen: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("authorization", "")
        seen["accept"] = request.headers.get("accept", "")
        seen["version"] = request.headers.get("x-github-api-version", "")
        seen["path"] = request.url.path
        return httpx.Response(
            200,
            json={"id": 42, "account": {"login": "acme", "type": "Organization"}, "suspended_by": None},
        )

    client = _client(handler)
    try:
        details = await client.get_installation(42)
    finally:
        await client.aclose()
    assert details.github_installation_id == 42
    assert details.account_login == "acme"
    assert details.account_type == "Organization"
    assert details.suspended is False
    assert seen["authorization"].startswith("Bearer ")
    assert seen["accept"] == "application/vnd.github+json"
    assert seen["version"] == "2022-11-28"
    assert seen["path"] == "/installation"


async def test_get_installation_suspended_flag() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": 42,
                "account": {"login": "acme", "type": "Organization"},
                "suspended_by": {"login": "admin"},
            },
        )

    client = _client(handler)
    try:
        details = await client.get_installation(42)
    finally:
        await client.aclose()
    assert details.suspended is True


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"id": 42},
        {"id": "42", "account": {"login": "acme", "type": "Organization"}},
        {"id": 42, "account": {"login": "", "type": "Organization"}},
        {"id": 42, "account": {"login": "acme"}},
        ["not-a-dict"],
    ],
)
async def test_get_installation_malformed_bodies(body) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = _client(handler)
    try:
        with pytest.raises(GitHubTransientError):
            await client.get_installation(42)
    finally:
        await client.aclose()


async def test_list_repositories_single_page() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total_count": 2, "repositories": [_repo(1, "a"), _repo(2, "b")]})

    client = _client(handler)
    try:
        repos = await client.list_repositories(42)
    finally:
        await client.aclose()
    assert [r.github_repository_id for r in repos] == [1, 2]
    assert repos[0].full_name == "acme/a"
    assert repos[0].default_branch == "main"
    assert repos[0].is_private is False


async def test_list_repositories_multiple_pages_via_link_header() -> None:
    pages_seen: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        pages_seen.append(page)
        if page == 1:
            items = [_repo(i) for i in range(1, 101)]  # full page (per_page=100)
            link = (
                '<https://api.github.com/installation/repositories?per_page=100&page=2>; rel="next", '
                '<https://api.github.com/installation/repositories?per_page=100&page=2>; rel="last"'
            )
            return httpx.Response(200, json={"total_count": 101, "repositories": items}, headers={"Link": link})
        return httpx.Response(200, json={"total_count": 101, "repositories": [_repo(101)]})

    client = _client(handler)
    try:
        repos = await client.list_repositories(42)
    finally:
        await client.aclose()
    assert pages_seen == [1, 2]
    assert len(repos) == 101
    assert repos[-1].github_repository_id == 101


async def test_list_repositories_partial_failure_raises_no_partial_result() -> None:
    attempts = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            items = [_repo(i) for i in range(1, 101)]
            return httpx.Response(200, json={"total_count": 150, "repositories": items})
        attempts["n"] += 1
        return httpx.Response(503, json={})

    client = _client(handler, retries=1)
    try:
        with pytest.raises(GitHubTransientError):
            await client.list_repositories(42)
    finally:
        await client.aclose()
    assert attempts["n"] == 2  # initial + 1 retry, then gave up


async def test_transient_error_retried_then_succeeds() -> None:
    calls = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(502, json={})
        return httpx.Response(200, json={"total_count": 1, "repositories": [_repo(7)]})

    client = _client(handler, retries=2)
    try:
        repos = await client.list_repositories(42)
    finally:
        await client.aclose()
    assert [r.github_repository_id for r in repos] == [7]
    assert calls["n"] == 3


async def test_auth_error_not_retried() -> None:
    calls = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"message": "Bad credentials"})

    client = _client(handler, retries=2)
    try:
        with pytest.raises(GitHubAuthError):
            await client.list_repositories(42)
    finally:
        await client.aclose()
    assert calls["n"] == 1


async def test_rate_limit_429_carries_retry_after() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={}, headers={"Retry-After": "30"})

    client = _client(handler)
    try:
        with pytest.raises(GitHubRateLimitError) as excinfo:
            await client.list_repositories(42)
    finally:
        await client.aclose()
    assert excinfo.value.retry_after_seconds == 30.0


async def test_rate_limit_403_zero_remaining() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={}, headers={"x-ratelimit-remaining": "0", "Retry-After": "12"})

    client = _client(handler)
    try:
        with pytest.raises(GitHubRateLimitError) as excinfo:
            await client.list_repositories(42)
    finally:
        await client.aclose()
    assert excinfo.value.retry_after_seconds == 12.0


async def test_404_maps_to_installation_not_found() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    client = _client(handler)
    try:
        with pytest.raises(GitHubInstallationNotFoundError):
            await client.get_installation(42)
    finally:
        await client.aclose()


async def test_timeout_is_transient_and_bounded() -> None:
    calls = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("timed out", request=request)

    client = _client(handler, retries=1)
    try:
        with pytest.raises(GitHubTransientError):
            await client.list_repositories(42)
    finally:
        await client.aclose()
    assert calls["n"] == 2


@pytest.mark.parametrize(
    "body",
    [
        {"repositories": []},  # missing total_count
        {"total_count": 1},  # missing repositories
        {"total_count": 1, "repositories": [{"id": 1}]},  # missing fields
        {"total_count": 1, "repositories": [{"id": 1, "name": "a", "full_name": "o/a", "private": "no"}]},
    ],
)
async def test_list_repositories_malformed_bodies(body: dict) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = _client(handler)
    try:
        with pytest.raises(GitHubTransientError):
            await client.list_repositories(42)
    finally:
        await client.aclose()


async def test_nonpositive_installation_id_rejected() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    client = _client(handler)
    try:
        with pytest.raises(GitHubAppConfigError):
            await client.list_repositories(0)
        with pytest.raises(GitHubAppConfigError):
            await client.get_installation(-1)
    finally:
        await client.aclose()


async def test_empty_token_rejected_at_construction() -> None:
    with pytest.raises(GitHubAppConfigError):
        GitHubInstallationClient(
            installation_token="",
            api_base_url="https://api.github.com",
            api_version="2022-11-28",
        )


async def test_client_closes_cleanly_twice() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total_count": 0, "repositories": []})

    client = _client(handler)
    async with client:
        repos = await client.list_repositories(42)
    assert repos == []
    await client.aclose()  # second close must not raise
