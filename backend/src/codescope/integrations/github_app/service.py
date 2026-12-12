"""High-level GitHub App token service used by future API clients."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from functools import lru_cache

from codescope.config import Settings, get_settings
from codescope.integrations.github_app.cache import (
    GitHubInstallationTokenCache,
    get_installation_token_cache,
)
from codescope.integrations.github_app.errors import GitHubAppConfigError, GitHubTransientError
from codescope.integrations.github_app.jwt_generator import GitHubAppJwtConfig, mint_github_app_jwt
from codescope.integrations.github_app.tokens import (
    GitHubInstallationTokenExchanger,
    InstallationAccessToken,
)
from codescope.observability.logging import get_logger

logger = get_logger(__name__)


class GitHubAppTokenService:
    """
    Mint App JWTs and exchange for cached installation access tokens.

    This service does not log tokens or private keys.
    """

    def __init__(
        self,
        settings: Settings,
        cache: GitHubInstallationTokenCache,
        *,
        max_transient_retries: int = 2,
    ) -> None:
        self._settings = settings
        self._cache = cache
        self._max_transient_retries = max_transient_retries
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    @classmethod
    def from_settings(cls, settings: Settings, cache: GitHubInstallationTokenCache) -> GitHubAppTokenService:
        return cls(settings=settings, cache=cache)

    def _require_config(self) -> tuple[str, str]:
        app_id = self._settings.github_app_id
        pem = self._settings.github_app_private_key
        if not app_id or not pem:
            raise GitHubAppConfigError(
                "GitHub App is not configured (set GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY)"
            )
        return app_id, pem

    def create_app_jwt(self) -> str:
        app_id, pem = self._require_config()
        return mint_github_app_jwt(GitHubAppJwtConfig(app_id=app_id, private_key_pem=pem))

    async def get_installation_access_token(self, installation_id: int) -> InstallationAccessToken:
        if installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")

        async def refresher() -> InstallationAccessToken:
            app_id, pem = self._require_config()
            jwt_token = mint_github_app_jwt(GitHubAppJwtConfig(app_id=app_id, private_key_pem=pem))
            exchanger = GitHubInstallationTokenExchanger(
                app_jwt=jwt_token,
                api_base_url=self._settings.github_api_base_url,
                api_version=self._settings.github_api_version,
            )
            last_exc: Exception | None = None
            for attempt in range(self._max_transient_retries + 1):
                try:
                    return await exchanger.create_installation_access_token(installation_id)
                except GitHubTransientError as exc:
                    if attempt < self._max_transient_retries:
                        delay = min(2.0**attempt, 4.0)
                        logger.warning(
                            "github.installation_token_retry",
                            attempt=attempt + 1,
                            delay_seconds=delay,
                        )
                        await self._sleep(delay)
                        last_exc = exc
                        continue
                    raise
            if last_exc is not None:
                raise last_exc
            raise GitHubAppConfigError("Failed to obtain installation access token")

        return await self._cache.get_or_refresh(installation_id, refresher)

    async def invalidate_installation_token(self, installation_id: int) -> None:
        """Drop any cached token for an installation (suspend/delete hook)."""
        if installation_id <= 0:
            raise GitHubAppConfigError("installation_id must be a positive integer")
        await self._cache.invalidate(installation_id)


@lru_cache(maxsize=1)
def get_github_app_token_service() -> GitHubAppTokenService:
    settings = get_settings()
    cache = get_installation_token_cache()
    return GitHubAppTokenService.from_settings(settings, cache)
