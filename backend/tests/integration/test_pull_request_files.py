"""PostgreSQL integration tests for Task 3 PR file ingestion.

Verify real PostgreSQL behavior SQLite cannot: the composite tenant
foreign key on pull_request_files, unique (PR, filename) identity,
status/count check constraints, and idempotent upsert through the real
tables. Uses the session-scoped test database fixture from conftest.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from codescope.infrastructure.database.models import (
    GitHubInstallation,
    Organization,
    PullRequest,
    PullRequestFile,
    Repository,
)
from codescope.services.github_installations import ACTIVE
from codescope.services.pull_request_files import PullRequestFilesSyncService
from codescope.services.pull_request_webhooks import PullRequestWebhookService
from tests.unit.test_pull_request_files import FakePRClient
from tests.unit.test_pull_request_webhooks import GID, RID, StubTokenService, _pr_payload
from datetime import UTC, datetime

PR_NODE = "PR_kwDO0001"


async def _tenant(db_session, suffix: str):
    org = Organization(name="org", slug=f"org-{suffix}", status="active")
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


async def _make_pr(db_session):
    org, inst, repo = await _tenant(db_session, uuid.uuid4().hex[:8])
    await db_session.commit()
    pr = await PullRequestWebhookService().handle_pull_request_event(
        db_session, payload=_pr_payload("opened"), action="opened",
        github_installation_id=GID, delivery_id=f"pg-{uuid.uuid4().hex[:12]}",
    )
    await db_session.commit()
    return org, inst, repo, pr


async def test_files_persist_on_postgres(db_session) -> None:
    org, inst, repo, pr = await _make_pr(db_session)

    service = PullRequestFilesSyncService(
        StubTokenService(),
        client_factory=lambda token: FakePRClient(),
    )
    report = await service.sync_pull_request_files(
        db_session, pull_request=pr, github_installation_id=GID, action="opened"
    )
    await db_session.commit()

    assert report.files_stored == 2
    stored = await db_session.get(PullRequest, pr.id)
    assert stored.files_sync_state == "complete"
    assert stored.files_stored_count == 2
    files = list(
        (
            await db_session.execute(
                select(PullRequestFile).where(PullRequestFile.pull_request_id == pr.id)
            )
        ).scalars().all()
    )
    assert {f.filename for f in files} == {"src/app.py", "src/new.py"}
    assert all(f.organization_id == org.id for f in files)
    assert all(f.patch is not None for f in files)


async def test_duplicate_sync_is_idempotent_on_postgres(db_session) -> None:
    org, inst, repo, pr = await _make_pr(db_session)
    stub_cls = StubTokenService
    service = PullRequestFilesSyncService(stub_cls(), client_factory=lambda token: FakePRClient())

    await service.sync_pull_request_files(
        db_session, pull_request=pr, github_installation_id=GID, action="synchronize"
    )
    await db_session.commit()
    await service.sync_pull_request_files(
        db_session, pull_request=pr, github_installation_id=GID, action="synchronize"
    )
    await db_session.commit()

    files = list(
        (
            await db_session.execute(
                select(PullRequestFile).where(PullRequestFile.pull_request_id == pr.id)
            )
        ).scalars().all()
    )
    assert len(files) == 2


async def test_file_constraints_and_tenant_fk(db_engine, db_session) -> None:
    org, inst, repo, pr = await _make_pr(db_session)
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    now = datetime.now(UTC)

    async def _expect_violation(**overrides) -> None:
        fields = dict(
            pull_request_id=pr.id,
            organization_id=org.id,
            filename="other.py",
            status="added",
            additions=1,
            deletions=0,
            changes=1,
            patch="@@",
            patch_missing=False,
            commit_sha="abc123",
            synced_at=now,
        )
        fields.update(overrides)
        async with factory() as s:
            s.add(PullRequestFile(**fields))
            with pytest.raises(IntegrityError):
                await s.flush()
            await s.rollback()

    # First insert of src/app.py succeeds; a second one conflicts.
    async with factory() as s:
        s.add(PullRequestFile(
            pull_request_id=pr.id, organization_id=org.id, filename="src/app.py",
            status="modified", additions=1, deletions=0, changes=1, patch="@@",
            patch_missing=False, commit_sha="abc123", synced_at=now,
        ))
        await s.flush()
        await s.commit()
    await _expect_violation(filename="src/app.py")  # second insert conflicts

    # Unknown status violates the check constraint.
    await _expect_violation(status="copied", filename="x1.py")
    # Negative counts violate check constraints.
    await _expect_violation(additions=-1, filename="x2.py")

    # Cross-tenant: a file row for org A cannot point at org B's PR.
    org_b = Organization(name="org-b", slug=f"b-{uuid.uuid4().hex[:8]}", status="active")
    async with factory() as s:
        s.add(org_b)
        await s.flush()
    await _expect_violation(organization_id=org_b.id, filename="x3.py")

    rows = list(
        (
            await db_session.execute(
                select(PullRequestFile).where(PullRequestFile.pull_request_id == pr.id)
            )
        ).scalars().all()
    )
    assert {r.filename for r in rows} == {"src/app.py"}
