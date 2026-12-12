"""Integration tests for tenant isolation and authorization (PostgreSQL required)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from codescope.auth.context import OrgRole, Permission, require_permission
from codescope.auth.errors import (
    AuthenticationRequiredError,
    InactiveAccountError,
    MembershipNotFoundError,
    TenantResourceNotFoundError,
)
from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    OrganizationMembership,
    Repository,
    User,
)
from codescope.services.tenant_context import resolve_tenant_context
from codescope.services import tenant_repos


@pytest.mark.asyncio
async def test_user_a_can_access_org_a_resources(db_session: AsyncSession):
    org_a = Organization(name="OrgA", slug="orga", status="active")
    user_a = User(email="a@example.com", display_name="A", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    gi = GitHubInstallation(
        organization_id=org_a.id,
        github_installation_id=111,
        account_login="orga",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi)
    await db_session.flush()
    repo = Repository(
        organization_id=org_a.id,
        github_installation_id=gi.id,
        github_repository_id=100,
        name="r1",
        full_name="orga/r1",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add(repo)
    await db_session.flush()

    ctx = await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)
    assert ctx.organization_id == org_a.id
    assert ctx.role == OrgRole.OWNER

    got_repo = await tenant_repos.get_repository_for_org(
        db_session, organization_id=org_a.id, repository_id=repo.id
    )
    assert got_repo.id == repo.id

    got_inst = await tenant_repos.get_installation_for_org(
        db_session, organization_id=org_a.id, installation_id=gi.id
    )
    assert got_inst.id == gi.id


@pytest.mark.asyncio
async def test_user_a_cannot_read_org_b_repos(db_session: AsyncSession):
    org_a = Organization(name="OrgA2", slug="orga2", status="active")
    org_b = Organization(name="OrgB2", slug="orgb2", status="active")
    user_a = User(email="a2@example.com", display_name="A2", account_status="active")
    db_session.add_all([org_a, org_b, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    gi_b = GitHubInstallation(
        organization_id=org_b.id,
        github_installation_id=222,
        account_login="orgb",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi_b)
    await db_session.flush()
    repo_b = Repository(
        organization_id=org_b.id,
        github_installation_id=gi_b.id,
        github_repository_id=200,
        name="rb",
        full_name="orgb/rb",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add(repo_b)
    await db_session.flush()

    with pytest.raises(TenantResourceNotFoundError):
        await tenant_repos.get_repository_for_org(
            db_session, organization_id=org_a.id, repository_id=repo_b.id
        )


@pytest.mark.asyncio
async def test_user_a_cannot_update_org_b_repos(db_session: AsyncSession):
    org_a = Organization(name="OrgA3", slug="orga3", status="active")
    org_b = Organization(name="OrgB3", slug="orgb3", status="active")
    user_a = User(email="a3@example.com", display_name="A3", account_status="active")
    db_session.add_all([org_a, org_b, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()
    gi_b = GitHubInstallation(
        organization_id=org_b.id,
        github_installation_id=333,
        account_login="orgb3",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi_b)
    await db_session.flush()
    repo_b = Repository(
        organization_id=org_b.id,
        github_installation_id=gi_b.id,
        github_repository_id=300,
        name="rb3",
        full_name="orgb3/rb3",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add(repo_b)
    await db_session.flush()

    with pytest.raises(TenantResourceNotFoundError):
        await tenant_repos.update_repository_for_org(
            db_session, organization_id=org_a.id, repository_id=repo_b.id, name="hacked"
        )


@pytest.mark.asyncio
async def test_user_a_cannot_delete_org_b_repos(db_session: AsyncSession):
    org_a = Organization(name="OrgA4", slug="orga4", status="active")
    org_b = Organization(name="OrgB4", slug="orgb4", status="active")
    user_a = User(email="a4@example.com", display_name="A4", account_status="active")
    db_session.add_all([org_a, org_b, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()
    gi_b = GitHubInstallation(
        organization_id=org_b.id,
        github_installation_id=444,
        account_login="orgb4",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi_b)
    await db_session.flush()
    repo_b = Repository(
        organization_id=org_b.id,
        github_installation_id=gi_b.id,
        github_repository_id=400,
        name="rb4",
        full_name="orgb4/rb4",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add(repo_b)
    await db_session.flush()

    with pytest.raises(TenantResourceNotFoundError):
        await tenant_repos.delete_repository_for_org(
            db_session, organization_id=org_a.id, repository_id=repo_b.id
        )


@pytest.mark.asyncio
async def test_user_a_cannot_access_org_b_installations(db_session: AsyncSession):
    org_a = Organization(name="OrgA5", slug="orga5", status="active")
    org_b = Organization(name="OrgB5", slug="orgb5", status="active")
    user_a = User(email="a5@example.com", display_name="A5", account_status="active")
    db_session.add_all([org_a, org_b, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()
    gi_b = GitHubInstallation(
        organization_id=org_b.id,
        github_installation_id=555,
        account_login="orgb5",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi_b)
    await db_session.flush()

    with pytest.raises(TenantResourceNotFoundError):
        await tenant_repos.get_installation_for_org(
            db_session, organization_id=org_a.id, installation_id=gi_b.id
        )


@pytest.mark.asyncio
async def test_no_membership_rejected(db_session: AsyncSession):
    org_a = Organization(name="OrgA6", slug="orga6", status="active")
    user_a = User(email="a6@example.com", display_name="A6", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()

    with pytest.raises(MembershipNotFoundError):
        await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)


@pytest.mark.asyncio
async def test_inactive_membership_rejected(db_session: AsyncSession):
    org_a = Organization(name="OrgA7", slug="orga7", status="active")
    user_a = User(email="a7@example.com", display_name="A7", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="MEMBER", status="inactive"
        )
    )
    await db_session.flush()

    with pytest.raises(InactiveAccountError):
        await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)


@pytest.mark.asyncio
async def test_inactive_org_rejected(db_session: AsyncSession):
    org_a = Organization(name="OrgA8", slug="orga8", status="inactive")
    user_a = User(email="a8@example.com", display_name="A8", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    with pytest.raises(InactiveAccountError):
        await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)


@pytest.mark.asyncio
async def test_member_cannot_do_admin_only(db_session: AsyncSession):
    org_a = Organization(name="OrgA9", slug="orga9", status="active")
    user_a = User(email="a9@example.com", display_name="A9", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="MEMBER", status="active"
        )
    )
    await db_session.flush()

    ctx = await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)
    with pytest.raises(PermissionError):
        require_permission(ctx, Permission.MEMBERSHIP_MANAGE)


@pytest.mark.asyncio
async def test_admin_cannot_do_owner_only(db_session: AsyncSession):
    org_a = Organization(name="OrgA10", slug="orga10", status="active")
    user_a = User(email="a10@example.com", display_name="A10", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="ADMIN", status="active"
        )
    )
    await db_session.flush()

    ctx = await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)
    with pytest.raises(PermissionError):
        require_permission(ctx, Permission.ORG_OWNER_ONLY)


@pytest.mark.asyncio
async def test_owner_can_do_admin_ops(db_session: AsyncSession):
    org_a = Organization(name="OrgA11", slug="orga11", status="active")
    user_a = User(email="a11@example.com", display_name="A11", account_status="active")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    ctx = await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)
    require_permission(ctx, Permission.MEMBERSHIP_MANAGE)  # should not raise
    require_permission(ctx, Permission.ORG_OWNER_ONLY)  # should not raise


@pytest.mark.asyncio
async def test_inactive_user_cannot_obtain_tenant_context(db_session: AsyncSession):
    org_a = Organization(name="OrgA_inactive_user", slug="orga_inactive_user", status="active")
    user_a = User(email="inactive_user@example.com", display_name="IU", account_status="inactive")
    db_session.add_all([org_a, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    with pytest.raises(InactiveAccountError):
        await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_a.id)


@pytest.mark.asyncio
async def test_user_a_cannot_obtain_org_b_tenant_context_by_passing_org_b_id(db_session: AsyncSession):
    org_a = Organization(name="OrgA_cross", slug="orga_cross", status="active")
    org_b = Organization(name="OrgB_cross", slug="orgb_cross", status="active")
    user_a = User(email="cross@example.com", display_name="Cross", account_status="active")
    db_session.add_all([org_a, org_b, user_a])
    await db_session.flush()
    db_session.add(
        OrganizationMembership(
            organization_id=org_a.id, user_id=user_a.id, role="OWNER", status="active"
        )
    )
    await db_session.flush()

    # User A tries to resolve context for Org B -> must be rejected (no membership)
    with pytest.raises(MembershipNotFoundError):
        await resolve_tenant_context(db_session, user_id=user_a.id, organization_id=org_b.id)


@pytest.mark.asyncio
async def test_nonexistent_user_cannot_obtain_tenant_context(db_session: AsyncSession):
    org_a = Organization(name="OrgA_no_user", slug="orga_no_user", status="active")
    db_session.add(org_a)
    await db_session.flush()

    fake_user_id = uuid.uuid4()
    with pytest.raises(AuthenticationRequiredError):
        await resolve_tenant_context(db_session, user_id=fake_user_id, organization_id=org_a.id)
