"""Integration tests for core multi-tenant models (require PostgreSQL)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    OrganizationMembership,
    Repository,
    User,
)


@pytest.mark.asyncio
async def test_create_org_user_membership(db_session):
    org = Organization(name="Acme", slug="acme", status="active")
    user = User(email="a@acme.test", display_name="A", account_status="active")
    db_session.add_all([org, user])
    await db_session.flush()

    mem = OrganizationMembership(organization_id=org.id, user_id=user.id, role="owner", status="active")
    db_session.add(mem)
    await db_session.flush()

    assert mem.id is not None
    assert mem.organization_id == org.id
    assert mem.user_id == user.id


@pytest.mark.asyncio
async def test_duplicate_membership_rejected(db_session):
    org = Organization(name="Acme2", slug="acme2", status="active")
    user = User(email="b@acme.test", display_name="B", account_status="active")
    db_session.add_all([org, user])
    await db_session.flush()

    db_session.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role="member", status="active"))
    await db_session.flush()
    db_session.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role="member", status="active"))
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_user_in_multiple_orgs(db_session):
    u = User(email="multi@acme.test", display_name="Multi", account_status="active")
    o1 = Organization(name="O1", slug="o1", status="active")
    o2 = Organization(name="O2", slug="o2", status="active")
    db_session.add_all([u, o1, o2])
    await db_session.flush()
    db_session.add(OrganizationMembership(organization_id=o1.id, user_id=u.id, role="member", status="active"))
    db_session.add(OrganizationMembership(organization_id=o2.id, user_id=u.id, role="member", status="active"))
    await db_session.flush()
    res = await db_session.execute(select(OrganizationMembership).where(OrganizationMembership.user_id == u.id))
    assert len(res.scalars().all()) == 2


@pytest.mark.asyncio
async def test_github_installation_unique(db_session):
    org = Organization(name="GHOrg", slug="ghorg", status="active")
    db_session.add(org)
    await db_session.flush()
    gi = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=12345,
        account_login="acme",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi)
    await db_session.flush()

    db_session.add(
        GitHubInstallation(
            organization_id=org.id,
            github_installation_id=12345,
            account_login="acme2",
            account_type="Organization",
            installation_status="active",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_repository_tenant_consistency_enforced(db_session):
    org1 = Organization(name="Org1", slug="org1", status="active")
    org2 = Organization(name="Org2", slug="org2", status="active")
    db_session.add_all([org1, org2])
    await db_session.flush()

    gi = GitHubInstallation(
        organization_id=org1.id,
        github_installation_id=999,
        account_login="org1acct",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi)
    await db_session.flush()

    # Try to create repo under org2 but referencing org1's installation -> should fail (FK constraint)
    bad_repo = Repository(
        organization_id=org2.id,
        github_installation_id=gi.id,
        github_repository_id=1,
        name="r",
        full_name="org2/r",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add(bad_repo)
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_repository_ok_and_unique_repo_id(db_session):
    org = Organization(name="RepoOrg", slug="repoorg", status="active")
    db_session.add(org)
    await db_session.flush()
    gi = GitHubInstallation(
        organization_id=org.id,
        github_installation_id=777,
        account_login="repoorg",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add(gi)
    await db_session.flush()

    repo = Repository(
        organization_id=org.id,
        github_installation_id=gi.id,
        github_repository_id=1001,
        name="repo",
        full_name="repoorg/repo",
        default_branch="main",
        is_private=True,
        repository_status="active",
    )
    db_session.add(repo)
    await db_session.flush()

    db_session.add(
        Repository(
            organization_id=org.id,
            github_installation_id=gi.id,
            github_repository_id=1001,
            name="repo2",
            full_name="repoorg/repo2",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
