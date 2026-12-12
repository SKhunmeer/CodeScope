"""Tenant-scoped repository access (repositories, installations)."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.auth.errors import TenantResourceNotFoundError
from codescope.infrastructure.database.models import GitHubInstallation, Repository


async def get_repository_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    repository_id: uuid.UUID,
) -> Repository:
    # Enforce tenant scope directly in SQL.
    stmt = select(Repository).where(
        Repository.id == repository_id,
        Repository.organization_id == organization_id,
    )
    res = await session.execute(stmt)
    repo = res.scalar_one_or_none()
    if repo is None:
        raise TenantResourceNotFoundError("repository not found")
    return repo


async def list_repositories_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
) -> list[Repository]:
    stmt = select(Repository).where(Repository.organization_id == organization_id)
    res = await session.execute(stmt)
    return list(res.scalars().all())


async def update_repository_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    repository_id: uuid.UUID,
    **fields: object,
) -> Repository:
    # Load with tenant scope to ensure existence + ownership, then apply updates.
    repo = await get_repository_for_org(session, organization_id=organization_id, repository_id=repository_id)
    for k, v in fields.items():
        if hasattr(repo, k):
            setattr(repo, k, v)
    await session.flush()
    return repo


async def delete_repository_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    repository_id: uuid.UUID,
) -> None:
    # Enforce tenant scope directly in SQL delete.
    stmt = delete(Repository).where(
        Repository.id == repository_id,
        Repository.organization_id == organization_id,
    )
    res = await session.execute(stmt)
    if res.rowcount == 0:
        raise TenantResourceNotFoundError("repository not found")
    await session.flush()


async def get_installation_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    installation_id: uuid.UUID,
) -> GitHubInstallation:
    stmt = select(GitHubInstallation).where(
        GitHubInstallation.id == installation_id,
        GitHubInstallation.organization_id == organization_id,
    )
    res = await session.execute(stmt)
    inst = res.scalar_one_or_none()
    if inst is None:
        raise TenantResourceNotFoundError("installation not found")
    return inst


async def list_installations_for_org(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
) -> list[GitHubInstallation]:
    stmt = select(GitHubInstallation).where(GitHubInstallation.organization_id == organization_id)
    res = await session.execute(stmt)
    return list(res.scalars().all())


async def get_installation_by_github_id(
    session: AsyncSession,
    *,
    github_installation_id: int,
) -> GitHubInstallation | None:
    """Global lookup by GitHub installation ID (unique). Caller must still
    enforce tenant ownership before acting on the row."""
    stmt = select(GitHubInstallation).where(GitHubInstallation.github_installation_id == github_installation_id)
    res = await session.execute(stmt)
    return res.scalar_one_or_none()


async def get_repository_by_github_id(
    session: AsyncSession,
    *,
    github_repository_id: int,
) -> Repository | None:
    """Global lookup by GitHub repository ID (unique). Caller must still
    enforce tenant + installation ownership before acting on the row."""
    stmt = select(Repository).where(Repository.github_repository_id == github_repository_id)
    res = await session.execute(stmt)
    return res.scalar_one_or_none()


async def list_repositories_for_installation(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    installation_row_id: uuid.UUID,
) -> list[Repository]:
    stmt = select(Repository).where(
        Repository.organization_id == organization_id,
        Repository.github_installation_id == installation_row_id,
    )
    res = await session.execute(stmt)
    return list(res.scalars().all())
