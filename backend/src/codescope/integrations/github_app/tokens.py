"""Exchange GitHub App JWT for installation access tokens (async)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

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
class InstallationAccessToken:
    """Typed installation token result. Never log token/secret fields."""

    token: str
    expires_at: datetime
    permissions: dict[str, str] | None = None
    repository_selection: str | None = None


class GitHubInstallationTokenExchanger:
    """Call GitHub API to create installation access tokens."""

    def __init__(
        self,
        *,
        app_jwt: str,
        api_base_url: str,
        api_version: str,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._app_jwt = app_jwt
        self._api_base_url = api_base_url.rstrip("/")
        self._api_version = api_version
        self._timeout = timeout_seconds
        self._transport = transport

    async def create_installation_access_token(self, installation_id: int) -> InstallationAccessToken:
        if installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")

        url = f"{self._api_base_url}/app/installations/{installation_id}/access_tokens"
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._app_jwt}",
            "X-GitHub-Api-Version": self._api_version,
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                resp = await client.post(url, headers=headers, json={})
        except httpx.TimeoutException as exc:
            raise GitHubTransientError("GitHub API request timed out") from exc
        except httpx.RequestError as exc:
            raise GitHubTransientError("GitHub API network/request error") from exc

        if resp.status_code in (401, 403):
            # Do not include body details that may leak tokens; log status only.
            logger.warning(
                "github.installation_token_auth_failed",
                status_code=resp.status_code,
                installation_id=installation_id,
            )
            if resp.status_code == 403:
                # Could be rate limit; inspect headers conservatively
                remaining = resp.headers.get("x-ratelimit-remaining")
                if remaining == "0":
                    raise GitHubRateLimitError("GitHub API rate limit exceeded")
            raise GitHubAuthError("GitHub App authentication/authorization failed")

        if resp.status_code == 404:
            raise GitHubInstallationNotFoundError("GitHub App installation not found")

        if resp.status_code == 429:
            raise GitHubRateLimitError("GitHub API rate limit exceeded (429)")

        if resp.status_code >= 500:
            raise GitHubTransientError(f"GitHub API server error ({resp.status_code})")

        if resp.status_code != 201:
            raise GitHubTransientError(f"Unexpected GitHub response status ({resp.status_code})")

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise GitHubTransientError("Invalid JSON response from GitHub API") from exc

        token = data.get("token")
        expires_at_raw = data.get("expires_at")
        if not isinstance(token, str) or not token:
            raise GitHubTransientError("GitHub response missing installation token")
        if not isinstance(expires_at_raw, str) or not expires_at_raw:
            raise GitHubTransientError("GitHub response missing token expiration")

        try:
            # GitHub uses ISO8601 with Z
            expires_at = datetime.fromisoformat(expires_at_raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GitHubTransientError("Invalid token expiration format from GitHub") from exc

        perms = data.get("permissions")
        if perms is not None and not isinstance(perms, dict):
            perms = None
        repo_sel = data.get("repository_selection")
        if repo_sel is not None and not isinstance(repo_sel, str):
            repo_sel = None

        return InstallationAccessToken(
            token=token,
            expires_at=expires_at,
            permissions={str(k): str(v) for k, v in (perms or {}).items()} if perms else None,
            repository_selection=repo_sel,
        )