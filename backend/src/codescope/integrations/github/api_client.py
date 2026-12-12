"""Async GitHub REST API client for installation-scoped calls.

Uses installation access tokens from the Task 3.1 token service. The token
value is held only for the life of one client instance and is never logged.
Transient failures (timeouts, network errors, 5xx) are retried a bounded
number of times with backoff and jitter. Rate-limit responses carry the
`Retry-After` value when GitHub sends one and are not retried here, so the
caller decides how long to wait. Permanent failures (401/403, 404) raise
immediately.

HTTP status mapping (shared with the token exchanger's rules):
- 401/403 -> GitHubAuthError (403 with x-ratelimit-remaining: 0 -> rate limit)
- 404    -> GitHubInstallationNotFoundError
- 429    -> GitHubRateLimitError (with retry_after_seconds when present)
- 5xx    -> GitHubTransientError (retryable by the bounded retry loop)
- other non-2xx -> GitHubTransientError without retry semantics handled here
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from codescope.integrations.github_app.errors import (
    GitHubAppConfigError,
    GitHubAuthError,
    GitHubInstallationNotFoundError,
    GitHubRateLimitError,
    GitHubTransientError,
)
from codescope.observability.logging import get_logger

logger = get_logger(__name__)

@dataclass(frozen=True, slots=True)
class GitHubInstallationDetails:
    """Installation identity as reported by GitHub (never secrets)."""

    github_installation_id: int
    account_login: str
    account_type: str
    suspended: bool = False


@dataclass(frozen=True, slots=True)
class GitHubRepositoryData:
    """One repository accessible to an installation (never secrets)."""

    github_repository_id: int
    name: str
    full_name: str
    default_branch: str
    is_private: bool


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None  # HTTP-date form unsupported; caller applies default backoff


def _raise_for_status(resp: httpx.Response, *, not_found_message: str) -> None:
    status = resp.status_code
    if 200 <= status < 300:
        return
    if status in (401, 403):
        if status == 403 and resp.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubRateLimitError(retry_after_seconds=_parse_retry_after(resp.headers))
        logger.warning("github.api_auth_failed", status_code=status)
        raise GitHubAuthError("GitHub API authentication/authorization failed")
    if status == 404:
        raise GitHubInstallationNotFoundError(not_found_message)
    if status == 429:
        raise GitHubRateLimitError(retry_after_seconds=_parse_retry_after(resp.headers))
    # 5xx and any other unexpected status: treat as transient. The retry
    # loop in _get_json decides whether to retry based on the exception type.
    raise GitHubTransientError(f"GitHub API error ({status})")


class GitHubInstallationClient:
    """Calls GitHub endpoints with one installation's access token."""

    def __init__(
        self,
        *,
        installation_token: str,
        api_base_url: str,
        api_version: str,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        max_transient_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not installation_token:
            raise GitHubAppConfigError("installation token is required")
        self._token = installation_token
        self._base = api_base_url.rstrip("/")
        self._api_version = api_version
        self._timeout = timeout_seconds
        self._transport = transport
        self._max_transient_retries = max_transient_retries
        self._sleep: Callable[[float], Awaitable[None]] = sleep or asyncio.sleep
        self._client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": self._api_version,
        }

    def _http_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base,
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                headers=self._headers(),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> GitHubInstallationClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _get_json_once(self, path: str, params: dict[str, Any] | None) -> tuple[Any, httpx.Headers]:
        client = self._http_client()
        try:
            resp = await client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise GitHubTransientError("GitHub API request timed out") from exc
        except httpx.RequestError as exc:
            raise GitHubTransientError("GitHub API network/request error") from exc
        _raise_for_status(resp, not_found_message="GitHub resource not found")
        try:
            return resp.json(), resp.headers
        except Exception as exc:  # noqa: BLE001
            raise GitHubTransientError("Invalid JSON response from GitHub API") from exc

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> tuple[Any, httpx.Headers]:
        last_exc: GitHubTransientError | None = None
        for attempt in range(self._max_transient_retries + 1):
            try:
                return await self._get_json_once(path, params)
            except GitHubTransientError as exc:
                last_exc = exc
                if attempt < self._max_transient_retries:
                    delay = min(2.0**attempt, 4.0) + random.uniform(0, 0.25)  # noqa: S311 - jitter only
                    logger.warning(
                        "github.api_transient_retry",
                        attempt=attempt + 1,
                        delay_seconds=round(delay, 3),
                    )
                    await self._sleep(delay)
                    continue
                raise
        assert last_exc is not None  # unreachable; keeps type checkers happy
        raise last_exc

    async def get_installation(self, github_installation_id: int) -> GitHubInstallationDetails:
        """Fetch installation identity. Uses the caller token's own installation.

        GitHub resolves `GET /installation` against the installation token,
        so the returned id must match the token's installation. Callers must
        verify that match before persisting anything.
        """
        if github_installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")
        data, _ = await self._get_json("/installation")
        if not isinstance(data, dict):
            raise GitHubTransientError("GitHub installation response malformed")
        inst_id = data.get("id")
        account = data.get("account") or {}
        login = account.get("login") if isinstance(account, dict) else None
        acct_type = account.get("type") if isinstance(account, dict) else None
        if not isinstance(inst_id, int) or not isinstance(login, str) or not login or not isinstance(acct_type, str) or not acct_type:
            raise GitHubTransientError("GitHub installation response missing identity fields")
        return GitHubInstallationDetails(
            github_installation_id=inst_id,
            account_login=login,
            account_type=acct_type,
            suspended=bool(data.get("suspended_by")),
        )

    async def list_repositories(self, github_installation_id: int) -> list[GitHubRepositoryData]:
        """Fetch every repository accessible to the installation (all pages).

        Raises on any page failure. Partial results are never returned, so
        callers cannot reconcile (deactivate) from an incomplete listing.
        """
        if github_installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")
        collected: list[GitHubRepositoryData] = []
        page = 1
        per_page = 100
        while True:
            data, headers = await self._get_json(
                "/installation/repositories",
                params={"per_page": per_page, "page": page},
            )
            if not isinstance(data, dict):
                raise GitHubTransientError("GitHub repositories response malformed")
            total = data.get("total_count")
            if not isinstance(total, int) or total < 0:
                raise GitHubTransientError("GitHub repositories response missing total_count")
            repos = data.get("repositories")
            if not isinstance(repos, list):
                raise GitHubTransientError("GitHub repositories response missing list")
            for item in repos:
                collected.append(self._parse_repository(item))
            if len(collected) >= total:
                break
            if len(repos) < per_page:
                break
            link = headers.get("link", "")
            if link and 'rel="next"' not in link:
                break
            page += 1
        return collected

    @staticmethod
    def _parse_repository(item: Any) -> GitHubRepositoryData:
        if not isinstance(item, dict):
            raise GitHubTransientError("GitHub repository entry malformed")
        repo_id = item.get("id")
        name = item.get("name")
        full_name = item.get("full_name")
        default_branch = item.get("default_branch") or "main"
        private = item.get("private")
        if (
            not isinstance(repo_id, int)
            or not isinstance(name, str) or not name
            or not isinstance(full_name, str) or not full_name
            or not isinstance(default_branch, str) or not default_branch
            or not isinstance(private, bool)
        ):
            raise GitHubTransientError("GitHub repository entry missing fields")
        return GitHubRepositoryData(
            github_repository_id=repo_id,
            name=name,
            full_name=full_name,
            default_branch=default_branch,
            is_private=private,
        )
