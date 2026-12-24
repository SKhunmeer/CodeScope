"""Repository synchronization service.

Reconciles PostgreSQL `repositories` rows for ONE installation with what
GitHub currently reports. Rules that keep this safe:

- Only an active installation row owned by the caller's organization syncs.
- The full paginated listing must succeed before anything is written.
  A failure on any page aborts with no writes at all.
- Repositories are matched by their global GitHub ID. A row owned by
  another organization or another installation is a hard conflict: sync
  refuses rather than stealing or overwriting it.
- Rows are never deleted. A repository missing from a complete listing is
  marked inactive (repository_status), so history stays available.
- The caller owns the transaction: flush here, commit in the caller, so a
  failed commit rolls the whole reconciliation back.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from codescope.integrations.github.api_client import GitHubInstallationClient
from codescope.integrations.github_app.service import GitHubAppTokenService
from codescope.observability.logging import get_logger
from codescope.services import tenant_repos
from codescope.services.github_installations import GitHubInstallationService
from codescope.services.github_sync_errors import RepositoryOwnershipConflictError
from codescope.infrastructure.database.models import Repository

logger = get_logger(__name__)

REPO_ACTIVE = "active"
REPO_INACTIVE = "inactive"


@dataclass(slots=True)
class SyncReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    deactivated: int = 0
    reactivated: int = 0
    github_ids: list[int] = field(default_factory=list)
    deactivated_ids: list[uuid.UUID] = field(default_factory=list)


class RepositorySyncService:
    """Synchronize repository rows for one active installation."""

    def __init__(
        self,
        token_service: GitHubAppTokenService,
        installations: GitHubInstallationService | None = None,
        *,
        client_factory: Callable[[str], GitHubInstallationClient] | None = None,
    ) -> None:
        self._token_service = token_service
        self._installations = installations or GitHubInstallationService(
            token_service, client_factory=client_factory
        )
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

    async def sync_installation_repositories(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        installation_row_id: uuid.UUID,
    ) -> SyncReport:
        """Reconcile one installation's repositories. Caller must commit."""
        installation = await self._installations.require_active_for_org(
            session,
            organization_id=organization_id,
            installation_row_id=installation_row_id,
        )

        client = await self._client_for(installation.github_installation_id)
        try:
            remote = await client.list_repositories(installation.github_installation_id)
        finally:
            await client.aclose()
        # From here on the fetch fully succeeded; reconciliation is safe.

        report = SyncReport(github_ids=[r.github_repository_id for r in remote])
        seen_ids: set[int] = set()

        for item in remote:
            seen_ids.add(item.github_repository_id)
            existing = await tenant_repos.get_repository_by_github_id(
                session, github_repository_id=item.github_repository_id
            )
            if existing is not None and (
                existing.organization_id != organization_id
                or existing.github_installation_id != installation.id
            ):
                raise RepositoryOwnershipConflictError(
                    "GitHub repository is already recorded under another tenant or installation"
                )

            if existing is None:
                session.add(
                    Repository(
                        organization_id=organization_id,
                        github_installation_id=installation.id,
                        github_repository_id=item.github_repository_id,
                        name=item.name,
                        full_name=item.full_name,
                        default_branch=item.default_branch,
                        is_private=item.is_private,
                        repository_status=REPO_ACTIVE,
                    )
                )
                report.created += 1
                continue

            changed = (
                existing.name != item.name
                or existing.full_name != item.full_name
                or existing.default_branch != item.default_branch
                or existing.is_private != item.is_private
            )
            was_inactive = existing.repository_status != REPO_ACTIVE
            existing.name = item.name
            existing.full_name = item.full_name
            existing.default_branch = item.default_branch
            existing.is_private = item.is_private
            existing.repository_status = REPO_ACTIVE
            if was_inactive:
                report.reactivated += 1
            elif changed:
                report.updated += 1
            else:
                report.unchanged += 1

        # Deactivate only now: the complete listing succeeded above.
        local_rows = await tenant_repos.list_repositories_for_installation(
            session,
            organization_id=organization_id,
            installation_row_id=installation.id,
        )
        for row in local_rows:
            if row.github_repository_id not in seen_ids and row.repository_status == REPO_ACTIVE:
                row.repository_status = REPO_INACTIVE
                report.deactivated += 1
                report.deactivated_ids.append(row.id)

        await session.flush()
        logger.info(
            "github.repository_sync_complete",
            organization_id=str(organization_id),
            github_installation_id=installation.github_installation_id,
            created=report.created,
            updated=report.updated,
            deactivated=report.deactivated,
            reactivated=report.reactivated,
            unchanged=report.unchanged,
        )
        return report


__all__ = ["REPO_ACTIVE", "REPO_INACTIVE", "RepositorySyncService", "SyncReport"]
