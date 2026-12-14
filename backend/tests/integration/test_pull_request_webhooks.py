"""PostgreSQL integration tests for Task 2 PR webhook handling.

Verify real PostgreSQL behavior that SQLite cannot: JSONB payload
storage, the composite tenant foreign key, unique constraints, and
check constraints on ``pull_requests``. Uses the session-scoped test
database fixture from conftest (tables created/dropped per test).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    PullRequest,
    Repository,
)
from codescope.services.github_installations import ACTIVE
from codescope.services.pull_request_webhooks import PullRequestWebhookService

GID = 555
RID = 1001


def _pr_payload(action="opened", *, head_sha="abc123", merged=False):
    return {
        "action": action,
        "installation": {"id": GID},
        "repository": {"id": RID, "full_name": "acme/repo"},
        "pull_request": {
            "node_id": "PR_kwDO0001",
            "number": 7,
            "title": "Add feature",
            "body": "Please review this.",
            "state": "closed" if action == "closed" else "open",
            "merged": merged,
            "draft": False,
            "html_url": "https://github.com/acme/repo/pull/7",
            "user": {"id": 42, "login": "octocat"},
            "head": {"ref": "feature-x", "sha": head_sha},
            "base": {"ref": "main", "sha": "base0001"},
            "created_at": "2026-12-14T10:00:00Z",
            "updated_at": "2026-12-14T10:05:00Z",
            "closed_at": "2026-12-14T11:00:00Z" if action == "closed" else None,
            "merged_at": "2026-12-14T11:00:00Z" if (action == "closed" and merged) else None,
        },
    }


async def _tenant(db_session, slug_suffix: str):
    org = Organization(name="org", slug=f"org-{slug_suffix}", status="active")
    db_session.add(org)
    await db_session.flush()
    inst = GitHubInstallation(
        organization_id=org.id, github_installation_id=GID,
        account_login="acme", account_type="Organization", installation_status=ACTIVE,
    )
    db_session.add(inst)
    await db_session.flush()
    repo = Repository(
        organization_id=org.id, github_installation_id=inst.id,
        github_repository_id=RID, name="repo", full_name="acme/repo",
        default_branch="main", is_private=False, repository_status=ACTIVE,
    )
    db_session.add(repo)
    await db_session.flush()
    return org, inst, repo


async def test_pr_persisted_with_jsonb_payload(db_session) -> None:
    org, inst, repo = await _tenant(db_session, uuid.uuid4().hex[:8])
    await db_session.commit()

    service = PullRequestWebhookService()
    row = await service.handle_pull_request_event(
        db_session, payload=_pr_payload("opened"), action="opened",
        github_installation_id=GID, delivery_id=f"pg-{uuid.uuid4().hex[:12]}",
    )
    await db_session.commit()

    stored = await db_session.get(PullRequest, row.id)
    assert stored is not None
    assert stored.payload["head"]["sha"] == "abc123"
    assert stored.state == "open"
    assert stored.organization_id == org.id
    assert stored.repository_id == repo.id


async def test_pull_request_unique_constraints(db_engine, db_session) -> None:
    # Each violating insert runs in its own session: after an
    # IntegrityError the session transaction is dead and must not be
    # reused (pool_pre_ping would touch a broken connection).
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    org, inst, repo = await _tenant(db_session, uuid.uuid4().hex[:8])
    await db_session.commit()

    service = PullRequestWebhookService()
    row = await service.handle_pull_request_event(
        db_session, payload=_pr_payload("opened"), action="opened",
        github_installation_id=GID, delivery_id=f"pg-{uuid.uuid4().hex[:12]}",
    )
    await db_session.commit()

    async def _expect_violation(**overrides) -> None:
        fields = dict(
            organization_id=org.id, repository_id=repo.id,
            github_pr_id="PR_new", github_pr_number=999,
            title="dup", state="open", head_branch="x", base_branch="main", head_sha="s",
        )
        fields.update(overrides)
        async with factory() as s:
            s.add(PullRequest(**fields))
            with pytest.raises(IntegrityError):
                await s.flush()
            await s.rollback()

    await _expect_violation(github_pr_id=row.github_pr_id)
    await _expect_violation(github_pr_number=row.github_pr_number)
    await _expect_violation(state="merged")


async def test_pull_request_tenant_composite_fk(db_session) -> None:
    """A PR cannot point at another organization's repository."""
    org_a = Organization(name="org-a", slug=f"a-{uuid.uuid4().hex[:8]}", status="active")
    org_b = Organization(name="org-b", slug=f"b-{uuid.uuid4().hex[:8]}", status="active")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    inst_b = GitHubInstallation(
        organization_id=org_b.id, github_installation_id=777,
        account_login="b", account_type="Organization", installation_status=ACTIVE,
    )
    db_session.add(inst_b)
    await db_session.flush()
    repo_b = Repository(
        organization_id=org_b.id, github_installation_id=inst_b.id,
        github_repository_id=2002, name="brepo", full_name="b/repo",
        default_branch="main", is_private=False, repository_status=ACTIVE,
    )
    db_session.add(repo_b)
    await db_session.flush()

    bad = PullRequest(
        organization_id=org_a.id, repository_id=repo_b.id,
        github_pr_id="PR_cross", github_pr_number=1,
        title="cross", state="open", head_branch="x", base_branch="main", head_sha="s",
    )
    db_session.add(bad)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()

    rows = list((await db_session.execute(select(PullRequest))).scalars().all())
    assert rows == []
