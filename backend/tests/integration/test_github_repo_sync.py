"""Integration tests: repository synchronization service (real PostgreSQL).

GitHub HTTP is replaced by a fake client factory. The token service is a
stub. Each test verifies tenant scoping and the safety rules: no writes
before a complete fetch, no deactivation on partial failure, no deletes.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from codescope.auth.errors import TenantResourceNotFoundError
from codescope.integrations.github.api_client import GitHubRepositoryData
from codescope.integrations.github_app.errors import GitHubTransientError
from codescope.infrastructure.database.models import GitHubInstallation, Organization, Repository
from codescope.services.github_installations import ACTIVE, GitHubInstallationService
from codescope.services.github_repo_sync import REPO_ACTIVE, REPO_INACTIVE, RepositorySyncService
from codescope.services.github_sync_errors import (
    InstallationNotActiveError,
    RepositoryOwnershipConflictError,
)


class FakeClient:
    def __init__(self, repos: list[GitHubRepositoryData] | None = None, error: Exception | None = None) -> None:
        self._repos = repos or []
        self._error = error
        self.closed = False
        self.list_calls = 0

    async def list_repositories(self, github_installation_id: int) -> list[GitHubRepositoryData]:
        self.list_calls += 1
        if self._error is not None:
            raise self._error
        return list(self._repos)

    async def aclose(self) -> None:
        self.closed = True


class StubTokenService:
    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        return None


def _repo(repo_id: int, name: str = "repo", **overrides) -> GitHubRepositoryData:
    data = dict(
        github_repository_id=repo_id,
        name=name,
        full_name=f"acme/{name}",
        default_branch="main",
        is_private=False,
    )
    data.update(overrides)
    return GitHubRepositoryData(**data)


async def _make_org(db_session, slug: str) -> Organization:
    org = Organization(name=slug, slug=slug, status="active")
    db_session.add(org)
    await db_session.flush()
    return org


async def _make_installation(db_session, org: Organization, github_id: int = 555, status: str = ACTIVE) -> GitHubInstallation:
    row = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=github_id,
        account_login="acme",
        account_type="Organization",
        installation_status=status,
    )
    db_session.add(row)
    await db_session.flush()
    return row


def _sync_service(client: FakeClient) -> RepositorySyncService:
    stub = StubTokenService()
    return RepositorySyncService(
        stub,  # type: ignore[arg-type]
        GitHubInstallationService(stub, client_factory=lambda token: client),  # type: ignore[arg-type]
        client_factory=lambda token: client,
    )


async def _all_repos(db_session) -> list[Repository]:
    return list((await db_session.execute(select(Repository))).scalars().all())


async def test_sync_creates_then_rerun_is_idempotent(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst = await _make_installation(db_session, org)
    client = FakeClient(repos=[_repo(1, "a"), _repo(2, "b", is_private=True)])
    service = _sync_service(client)

    report = await service.sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )
    assert (report.created, report.updated, report.deactivated) == (2, 0, 0)
    rows = await _all_repos(db_session)
    assert len(rows) == 2
    assert {r.github_repository_id for r in rows} == {1, 2}
    assert all(r.organization_id == org.id for r in rows)
    assert all(r.github_installation_id == inst.id for r in rows)
    assert all(r.repository_status == REPO_ACTIVE for r in rows)
    by_id = {r.github_repository_id: r for r in rows}
    assert by_id[2].is_private is True

    report2 = await service.sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )
    assert report2.created == 0 and report2.unchanged == 2
    assert len(await _all_repos(db_session)) == 2
    assert client.closed is True


async def test_sync_updates_rename_branch_and_privacy(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst = await _make_installation(db_session, org)
    await _sync_service(FakeClient(repos=[_repo(1, "old-name")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )

    renamed = _repo(1, "new-name", full_name="acme/new-name", default_branch="develop", is_private=True)
    report = await _sync_service(FakeClient(repos=[renamed])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )
    assert report.updated == 1 and report.created == 0
    rows = await _all_repos(db_session)
    assert len(rows) == 1  # same row, not a duplicate
    assert rows[0].name == "new-name"
    assert rows[0].full_name == "acme/new-name"
    assert rows[0].default_branch == "develop"
    assert rows[0].is_private is True


async def test_sync_deactivates_missing_and_reactivates_returning(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst = await _make_installation(db_session, org)
    await _sync_service(FakeClient(repos=[_repo(1, "a"), _repo(2, "b")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )

    report = await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )
    assert report.deactivated == 1
    rows = {r.github_repository_id: r for r in await _all_repos(db_session)}
    assert len(rows) == 2  # row kept, not deleted
    assert rows[1].repository_status == REPO_ACTIVE
    assert rows[2].repository_status == REPO_INACTIVE

    report2 = await _sync_service(FakeClient(repos=[_repo(1, "a"), _repo(2, "b")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )
    assert report2.reactivated == 1
    rows = {r.github_repository_id: r for r in await _all_repos(db_session)}
    assert rows[2].repository_status == REPO_ACTIVE


async def test_failed_fetch_writes_nothing_and_deactivates_nothing(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst = await _make_installation(db_session, org)
    await _sync_service(FakeClient(repos=[_repo(1, "a"), _repo(2, "b")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst.id
    )

    failing = FakeClient(error=GitHubTransientError("GitHub down"))
    with pytest.raises(GitHubTransientError):
        await _sync_service(failing).sync_installation_repositories(
            db_session, organization_id=org.id, installation_row_id=inst.id
        )
    rows = {r.github_repository_id: r for r in await _all_repos(db_session)}
    assert len(rows) == 2
    assert all(r.repository_status == REPO_ACTIVE for r in rows.values())


async def test_sync_refused_for_suspended_installation(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst = await _make_installation(db_session, org, status="suspended")
    client = FakeClient(repos=[_repo(1, "a")])
    with pytest.raises(InstallationNotActiveError):
        await _sync_service(client).sync_installation_repositories(
            db_session, organization_id=org.id, installation_row_id=inst.id
        )
    assert client.list_calls == 0  # GitHub is never called for a suspended install
    assert await _all_repos(db_session) == []


async def test_sync_refused_for_other_tenant(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    other = await _make_org(db_session, "org-b")
    inst = await _make_installation(db_session, org)
    with pytest.raises(TenantResourceNotFoundError):
        await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
            db_session, organization_id=other.id, installation_row_id=inst.id
        )
    assert await _all_repos(db_session) == []


async def test_sync_conflict_when_repo_owned_by_other_tenant(db_session) -> None:
    org_a = await _make_org(db_session, "org-a")
    org_b = await _make_org(db_session, "org-b")
    inst_a = await _make_installation(db_session, org_a, github_id=555)
    inst_b = await _make_installation(db_session, org_b, github_id=777)
    # Repo 1 already belongs to org B.
    await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
        db_session, organization_id=org_b.id, installation_row_id=inst_b.id
    )

    with pytest.raises(RepositoryOwnershipConflictError):
        await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
            db_session, organization_id=org_a.id, installation_row_id=inst_a.id
        )
    rows = await _all_repos(db_session)
    assert len(rows) == 1
    assert rows[0].organization_id == org_b.id  # untouched


async def test_sync_conflict_when_repo_under_different_installation_same_org(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst1 = await _make_installation(db_session, org, github_id=555)
    inst2 = await _make_installation(db_session, org, github_id=777)
    await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst1.id
    )
    with pytest.raises(RepositoryOwnershipConflictError):
        await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
            db_session, organization_id=org.id, installation_row_id=inst2.id
        )


async def test_sync_unknown_installation_row_raises(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    with pytest.raises(TenantResourceNotFoundError):
        await _sync_service(FakeClient(repos=[])).sync_installation_repositories(
            db_session, organization_id=org.id, installation_row_id=uuid.uuid4()
        )


async def test_deactivated_installation_repos_not_touched_by_other_installation_sync(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    inst1 = await _make_installation(db_session, org, github_id=555)
    inst2 = await _make_installation(db_session, org, github_id=777)
    await _sync_service(FakeClient(repos=[_repo(1, "a")])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst1.id
    )
    # Second installation syncs an empty listing: only ITS rows reconcile.
    report = await _sync_service(FakeClient(repos=[])).sync_installation_repositories(
        db_session, organization_id=org.id, installation_row_id=inst2.id
    )
    assert report.deactivated == 0
    rows = await _all_repos(db_session)
    assert len(rows) == 1 and rows[0].repository_status == REPO_ACTIVE
