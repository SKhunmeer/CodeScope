"""GitHub App installation lifecycle service.

Association rule (security): an installation becomes linked to a CodeScope
organization only when ALL of these hold:
1. The caller holds INSTALL_MANAGE permission in that organization
   (owner/admin via TenantContext).
2. A Task 3.1 installation token was minted for the stated GitHub
   installation ID. Minting proves the App owns that installation.
3. GET /installation with that token returns the same installation ID.

A bare installation ID from a user or a future webhook never creates an
association by itself. Webhook handling is a later task; this service is
the boundary it will call after signature verification and after it has
resolved which organization (if any) an event belongs to.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from codescope.auth.context import Permission, TenantContext, require_permission
from codescope.integrations.github.api_client import (
    GitHubInstallationClient,
    GitHubInstallationDetails,
)
from codescope.integrations.github_app.errors import GitHubAppError
from codescope.integrations.github_app.service import GitHubAppTokenService
from codescope.observability.logging import get_logger
from codescope.services import tenant_repos
from codescope.services.github_sync_errors import (
    InstallationAlreadyClaimedError,
    InstallationIdentityMismatchError,
    InstallationNotActiveError,
    InstallationNotFoundForLifecycleError,
)
from codescope.infrastructure.database.models import GitHubInstallation

logger = get_logger(__name__)

ACTIVE = "active"
SUSPENDED = "suspended"
DELETED = "deleted"

ClientFactory = Callable[[str], GitHubInstallationClient]

class GitHubInstallationService:
    """Persist installation lifecycle state. Caller owns the transaction."""

    def __init__(
        self,
        token_service: GitHubAppTokenService,
        *,
        client_factory: Callable[[str], GitHubInstallationClient] | None = None,
    ) -> None:
        self._token_service = token_service
        self._client_factory = client_factory

    async def _client_for(self, github_installation_id: int) -> GitHubInstallationClient:
        access = await self._token_service.get_installation_access_token(github_installation_id)
        if self._client_factory is not None:
            return self._client_factory(access.token)
        settings = self._token_service._settings  # noqa: SLF001 - settings live on the token service
        return GitHubInstallationClient(
            installation_token=access.token,
            api_base_url=settings.github_api_base_url,
            api_version=settings.github_api_version,
        )

    async def associate_installation(
        self,
        session: AsyncSession,
        *,
        ctx: TenantContext,
        github_installation_id: int,
    ) -> GitHubInstallation:
        """Link a verified GitHub installation to ctx's organization.

        Idempotent: re-associating the same installation to the same
        organization returns the existing row with fresh account data.
        Raises InstallationAlreadyClaimedError if another organization
        owns it. The caller must commit.
        """
        require_permission(ctx, Permission.INSTALL_MANAGE)
        if github_installation_id <= 0:
            raise InstallationIdentityMismatchError("installation_id must be a positive integer")

        existing = await tenant_repos.get_installation_by_github_id(
            session, github_installation_id=github_installation_id
        )
        if existing is not None and existing.organization_id != ctx.organization_id:
            raise InstallationAlreadyClaimedError("installation is associated with another organization")

        client = await self._client_for(github_installation_id)
        try:
            details = await client.get_installation(github_installation_id)
        finally:
            await client.aclose()

        if details.github_installation_id != github_installation_id:
            raise InstallationIdentityMismatchError(
                "GitHub installation identity does not match the requested installation"
            )

        if existing is not None:
            existing.account_login = details.account_login
            existing.account_type = details.account_type
            if existing.installation_status != DELETED:
                existing.installation_status = SUSPENDED if details.suspended else ACTIVE
            await session.flush()
            return existing

        row = GitHubInstallation(
            organization_id=ctx.organization_id,
            github_installation_id=details.github_installation_id,
            account_login=details.account_login,
            account_type=details.account_type,
            installation_status=SUSPENDED if details.suspended else ACTIVE,
        )
        session.add(row)
        await session.flush()
        logger.info(
            "github.installation_associated",
            organization_id=str(ctx.organization_id),
            github_installation_id=details.github_installation_id,
        )
        return row

    async def _load_for_lifecycle(
        self, session: AsyncSession, *, github_installation_id: int
    ) -> GitHubInstallation:
        row = await tenant_repos.get_installation_by_github_id(
            session, github_installation_id=github_installation_id
        )
        if row is None:
            raise InstallationNotFoundForLifecycleError(
                "no CodeScope association exists for this installation"
            )
        return row

    async def record_installation_updated(
        self,
        session: AsyncSession,
        *,
        github_installation_id: int,
        account_login: str | None = None,
        account_type: str | None = None,
        suspended: bool | None = None,
    ) -> GitHubInstallation:
        """Apply an update notice. Deleted rows stay deleted (out-of-order safe)."""
        row = await self._load_for_lifecycle(session, github_installation_id=github_installation_id)
        if account_login:
            row.account_login = account_login
        if account_type:
            row.account_type = account_type
        if row.installation_status != DELETED and suspended is not None:
            row.installation_status = SUSPENDED if suspended else ACTIVE
        await session.flush()
        return row

    async def suspend_installation(
        self, session: AsyncSession, *, github_installation_id: int
    ) -> GitHubInstallation:
        row = await self._load_for_lifecycle(session, github_installation_id=github_installation_id)
        if row.installation_status != DELETED:
            row.installation_status = SUSPENDED
        await session.flush()
        await self._invalidate_token(github_installation_id)
        return row

    async def unsuspend_installation(
        self, session: AsyncSession, *, github_installation_id: int
    ) -> GitHubInstallation:
        row = await self._load_for_lifecycle(session, github_installation_id=github_installation_id)
        if row.installation_status != DELETED:
            row.installation_status = ACTIVE
        await session.flush()
        return row

    async def delete_installation(
        self, session: AsyncSession, *, github_installation_id: int
    ) -> GitHubInstallation:
        """Mark deleted/revoked. The row (and repository history) is kept."""
        row = await self._load_for_lifecycle(session, github_installation_id=github_installation_id)
        row.installation_status = DELETED
        await session.flush()
        await self._invalidate_token(github_installation_id)
        return row

    async def _invalidate_token(self, github_installation_id: int) -> None:
        try:
            await self._token_service.invalidate_installation_token(github_installation_id)
        except GitHubAppError as exc:
            logger.warning(
                "github.installation_token_invalidate_failed",
                error_type=type(exc).__name__,
            )

    async def require_active_for_org(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        installation_row_id: uuid.UUID,
    ) -> GitHubInstallation:
        """Load an installation by row ID inside one tenant and require active."""
        row = await tenant_repos.get_installation_for_org(
            session,
            organization_id=organization_id,
            installation_id=installation_row_id,
        )
        if row.installation_status != ACTIVE:
            raise InstallationNotActiveError(
                f"installation is not active (status: {row.installation_status})"
            )
        return row


__all__ = [
    "ACTIVE",
    "DELETED",
    "SUSPENDED",
    "GitHubInstallationService",
]
