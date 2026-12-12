"""Integration tests: installation lifecycle service (real PostgreSQL).

The GitHub HTTP layer is replaced by a fake client factory. The token
service is a stub that records invalidations. Tenant context is built
directly (the service boundary this task defines); HTTP auth wiring is a
later task.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from codescope.auth.context import CurrentUser, OrgRole, TenantContext
from codescope.integrations.github.api_client import GitHubInstallationDetails
from codescope.infrastructure.database.models import GitHubInstallation, Organization, OrganizationMembership, User
from codescope.services.github_installations import ACTIVE, DELETED, SUSPENDED, GitHubInstallationService
from codescope.services.github_sync_errors import (
    InstallationAlreadyClaimedError,
    InstallationIdentityMismatchError,
    InstallationNotActiveError,
    InstallationNotFoundForLifecycleError,
)


class FakeClient:
    def __init__(self, details: GitHubInstallationDetails | None = None, error: Exception | None = None) -> None:
        self._details = details
        self._error = error
        self.closed = False

    async def get_installation(self, github_installation_id: int) -> GitHubInstallationDetails:
        if self._error is not None:
            raise self._error
        assert self._details is not None
        return self._details

    async def aclose(self) -> None:
        self.closed = True


class StubTokenService:
    def __init__(self) -> None:
        self.invalidated: list[int] = []
        self.requested: list[int] = []

    async def get_installation_access_token(self, installation_id: int):
        self.requested.append(installation_id)

        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        self.invalidated.append(installation_id)


def _ctx(org_id: uuid.UUID, role: OrgRole = OrgRole.OWNER) -> TenantContext:
    return TenantContext(
        user=CurrentUser(user_id=uuid.uuid4()),
        organization_id=org_id,
        role=role,
        membership_status="active",
        organization_status="active",
    )


def _service(details: GitHubInstallationDetails | None = None, error: Exception | None = None):
    stub = StubTokenService()
    client = FakeClient(details=details, error=error)
    service = GitHubInstallationService(stub, client_factory=lambda token: client)  # type: ignore[arg-type]
    return service, stub, client


async def _make_org(db_session, slug: str) -> Organization:
    org = Organization(name=slug, slug=slug, status="active")
    db_session.add(org)
    await db_session.flush()
    return org


async def test_associate_creates_active_row(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, stub, client = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    row = await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    assert row.organization_id == org.id
    assert row.github_installation_id == 555
    assert row.account_login == "acme"
    assert row.account_type == "Organization"
    assert row.installation_status == ACTIVE
    assert stub.requested == [555]
    assert client.closed is True


async def test_associate_is_idempotent_and_refreshes_account(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    first = await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)

    service2, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme-renamed", account_type="User")
    )
    second = await service2.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    assert second.id == first.id
    assert second.account_login == "acme-renamed"
    assert second.account_type == "User"
    rows = (await db_session.execute(select(GitHubInstallation))).scalars().all()
    assert len(rows) == 1


async def test_associate_rejected_for_member_role(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, stub, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    with pytest.raises(PermissionError):
        await service.associate_installation(
            db_session, ctx=_ctx(org.id, role=OrgRole.MEMBER), github_installation_id=555
        )
    assert stub.requested == []  # permission check happens before any GitHub call


async def test_associate_allowed_for_admin(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    row = await service.associate_installation(
        db_session, ctx=_ctx(org.id, role=OrgRole.ADMIN), github_installation_id=555
    )
    assert row.installation_status == ACTIVE


async def test_associate_claimed_by_other_org_rejected(db_session) -> None:
    org_a = await _make_org(db_session, "org-a")
    org_b = await _make_org(db_session, "org-b")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    await service.associate_installation(db_session, ctx=_ctx(org_a.id), github_installation_id=555)
    with pytest.raises(InstallationAlreadyClaimedError):
        await service.associate_installation(db_session, ctx=_ctx(org_b.id), github_installation_id=555)
    # Original owner can still re-associate idempotently; other org's row count unchanged.
    rows = (await db_session.execute(select(GitHubInstallation))).scalars().all()
    assert len(rows) == 1 and rows[0].organization_id == org_a.id


async def test_associate_identity_mismatch_rejected(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=999, account_login="acme", account_type="Organization")
    )
    with pytest.raises(InstallationIdentityMismatchError):
        await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    rows = (await db_session.execute(select(GitHubInstallation))).scalars().all()
    assert rows == []


async def test_associate_suspended_installation_starts_suspended(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, _, _ = _service(
        GitHubInstallationDetails(
            github_installation_id=555, account_login="acme", account_type="Organization", suspended=True
        )
    )
    row = await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    assert row.installation_status == SUSPENDED


async def test_suspend_unsuspend_delete_cycle_and_token_invalidation(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, stub, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)

    suspended = await service.suspend_installation(db_session, github_installation_id=555)
    assert suspended.installation_status == SUSPENDED
    assert stub.invalidated == [555]

    again = await service.suspend_installation(db_session, github_installation_id=555)
    assert again.installation_status == SUSPENDED  # repeated notice is safe

    active = await service.unsuspend_installation(db_session, github_installation_id=555)
    assert active.installation_status == ACTIVE

    deleted = await service.delete_installation(db_session, github_installation_id=555)
    assert deleted.installation_status == DELETED
    assert stub.invalidated == [555, 555, 555]

    # Out-of-order safety: a late unsuspend/update must not resurrect a deleted row.
    resurrected = await service.unsuspend_installation(db_session, github_installation_id=555)
    assert resurrected.installation_status == DELETED
    updated = await service.record_installation_updated(
        db_session, github_installation_id=555, suspended=False
    )
    assert updated.installation_status == DELETED


async def test_lifecycle_for_unknown_installation_raises(db_session) -> None:
    service, _, _ = _service()
    with pytest.raises(InstallationNotFoundForLifecycleError):
        await service.suspend_installation(db_session, github_installation_id=1234)
    with pytest.raises(InstallationNotFoundForLifecycleError):
        await service.delete_installation(db_session, github_installation_id=1234)
    with pytest.raises(InstallationNotFoundForLifecycleError):
        await service.record_installation_updated(db_session, github_installation_id=1234, account_login="x")


async def test_record_updated_changes_account_fields(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    row = await service.record_installation_updated(
        db_session, github_installation_id=555, account_login="acme-new", account_type="User"
    )
    assert row.account_login == "acme-new"
    assert row.account_type == "User"
    assert row.installation_status == ACTIVE


async def test_require_active_rejects_suspended_and_cross_tenant(db_session) -> None:
    org = await _make_org(db_session, "org-a")
    other = await _make_org(db_session, "org-b")
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    row = await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)

    loaded = await service.require_active_for_org(
        db_session, organization_id=org.id, installation_row_id=row.id
    )
    assert loaded.id == row.id

    from codescope.auth.errors import TenantResourceNotFoundError

    with pytest.raises(TenantResourceNotFoundError):
        await service.require_active_for_org(
            db_session, organization_id=other.id, installation_row_id=row.id
        )

    await service.suspend_installation(db_session, github_installation_id=555)
    with pytest.raises(InstallationNotActiveError):
        await service.require_active_for_org(
            db_session, organization_id=org.id, installation_row_id=row.id
        )


async def test_associate_does_not_weaken_tenant_schema(db_session) -> None:
    # Existing constraint sanity: same GitHub installation ID cannot be inserted twice.
    org = await _make_org(db_session, "org-a")
    user = User(email="owner@example.test", display_name="Owner", account_status="active")
    db_session.add(user)
    await db_session.flush()
    membership = OrganizationMembership(
        organization_id=org.id, user_id=user.id, role="OWNER", status="active"
    )
    db_session.add(membership)
    await db_session.flush()
    service, _, _ = _service(
        GitHubInstallationDetails(github_installation_id=555, account_login="acme", account_type="Organization")
    )
    await service.associate_installation(db_session, ctx=_ctx(org.id), github_installation_id=555)
    dup = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=555,
        account_login="copy",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(dup)
    with pytest.raises(Exception) as excinfo:
        await db_session.flush()
    assert "uq_github_installation_github_id" in str(excinfo.value) or "unique" in str(excinfo.value).lower()
