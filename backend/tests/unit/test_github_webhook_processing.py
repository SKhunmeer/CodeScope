"""Tests: webhook dispatcher, receipt store, retry, and worker (Task 3.4).

Runs against a real SQLite database through the same async session
path. PostgreSQL-specific claim behavior (FOR UPDATE SKIP LOCKED) is
covered separately in tests/integration and is NOT claimed here.

GitHub HTTP is replaced by a fake client factory; the token service is
a stub, following the Task 3.2 test pattern.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.config import Settings
from codescope.infrastructure.database.models import (
    Base,
    GitHubInstallation,
    GitHubWebhookReceipt,
    Organization,
    Repository,
)
from codescope.integrations.github.api_client import GitHubInstallationDetails, GitHubRepositoryData
from codescope.integrations.github_app.errors import GitHubTransientError
from codescope.services.github_installations import ACTIVE, DELETED, SUSPENDED, GitHubInstallationService
from codescope.services.github_repo_sync import RepositorySyncService
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_receipt_store import ClaimedReceipt, claim_batch, sanitize_error
from codescope.services.webhook_worker import (
    WebhookWorker,
    WorkerConfig,
    compute_retry_delay_seconds,
)

pytest.importorskip("aiosqlite")

GID = 555


class FakeClient:
    def __init__(self, details=None, repos=None, error=None):
        self._details = details or GitHubInstallationDetails(
            github_installation_id=GID, account_login="acme", account_type="Organization"
        )
        self._repos = repos or []
        self._error = error
        self.list_calls = 0
        self.detail_calls = 0
        self.closed = False

    async def get_installation(self, github_installation_id: int):
        self.detail_calls += 1
        if self._error is not None:
            raise self._error
        return self._details

    async def list_repositories(self, github_installation_id: int):
        self.list_calls += 1
        if self._error is not None:
            raise self._error
        return list(self._repos)

    async def aclose(self) -> None:
        self.closed = True


class StubTokenService:
    def __init__(self):
        self.invalidated: list[int] = []

    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        self.invalidated.append(installation_id)


def _repo(repo_id: int, name: str = "repo") -> GitHubRepositoryData:
    return GitHubRepositoryData(
        github_repository_id=repo_id, name=name, full_name=f"acme/{name}",
        default_branch="main", is_private=False,
    )


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/wh.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    yield factory
    await engine.dispose()


async def _org(factory, slug="org-a") -> Organization:
    async with factory() as s:
        org = Organization(name=slug, slug=slug, status="active")
        s.add(org)
        await s.commit()
        await s.refresh(org)
        return org


async def _installation(factory, org_id, github_id=GID, status=ACTIVE) -> GitHubInstallation:
    async with factory() as s:
        row = GitHubInstallation(
            organization_id=org_id, github_installation_id=github_id,
            account_login="acme", account_type="Organization", installation_status=status,
        )
        s.add(row)
        await s.commit()
        await s.refresh(row)
        return row


async def _receipt(factory, event="installation", payload=None, gid=GID, delivery=None, **fields) -> GitHubWebhookReceipt:
    async with factory() as s:
        row = GitHubWebhookReceipt(
            github_delivery_id=delivery or uuid.uuid4().hex,
            event_type=event,
            payload=payload or {"action": "created", "installation": {"id": gid}},
            payload_size_bytes=42,
            github_installation_id=gid,
            **fields,
        )
        s.add(row)
        await s.commit()
        await s.refresh(row)
        return row


async def _load(factory, model, rid):
    async with factory() as s:
        return await s.get(model, rid)


def _services(client: FakeClient):
    stub = StubTokenService()
    lifecycle = GitHubInstallationService(stub, client_factory=lambda token: client)  # type: ignore[arg-type]
    sync = RepositorySyncService(stub, lifecycle, client_factory=lambda token: client)  # type: ignore[arg-type]
    dispatcher = WebhookDispatcher(stub, lifecycle_service=lifecycle, sync_service=sync)  # type: ignore[arg-type]
    return dispatcher, stub


def _worker(factory, dispatcher, **cfg) -> WebhookWorker:
    return WebhookWorker(factory, dispatcher, WorkerConfig(**cfg))


def _claimed(row: GitHubWebhookReceipt, attempt=1, maxa=5) -> ClaimedReceipt:
    return ClaimedReceipt(
        id=row.id, github_delivery_id=row.github_delivery_id, event_type=row.event_type,
        payload=dict(row.payload or {}), github_installation_id=row.github_installation_id,
        attempt_count=attempt, max_attempts=maxa,
    )


async def _dispatch(factory, dispatcher, receipt_row):
    """Claim through the store in one session, dispatch in another, commit."""
    now = datetime.now(UTC)
    async with factory() as s:
        rows = await claim_batch(
            s, now=now, limit=10, claimed_by="test-worker",
            lease_expires_at=now + timedelta(minutes=5), max_attempts=5,
        )
        claimed = [r for r in rows if r.id == receipt_row.id]
        assert claimed, "receipt was not claimable"
        snap = _claimed(claimed[0])
        await s.commit()
    async with factory() as s:
        outcome = await dispatcher.dispatch(s, snap)
        await s.commit()
        return outcome


# --------------------------------------------------------------------- #
# Retry math + config
# --------------------------------------------------------------------- #


def test_backoff_exponential_and_capped():
    kw = dict(initial_delay_seconds=5.0, max_delay_seconds=300.0)
    assert compute_retry_delay_seconds(1, **kw) == 5.0
    assert compute_retry_delay_seconds(2, **kw) == 10.0
    assert compute_retry_delay_seconds(3, **kw) == 20.0
    assert compute_retry_delay_seconds(99, **kw) == 300.0
    assert compute_retry_delay_seconds(1, retry_after_seconds=42.0, **kw) == 42.0
    assert compute_retry_delay_seconds(1, retry_after_seconds=9999.0, **kw) == 300.0


def test_worker_config_rejects_max_below_initial():
    with pytest.raises(ValueError):
        WorkerConfig(initial_retry_delay_seconds=10.0, max_retry_delay_seconds=5.0)


def test_worker_config_defaults_from_settings():
    settings = Settings(
        database_url="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope",
        redis_url="redis://localhost:6380/0", environment="test", log_format="console",
    )
    cfg = WorkerConfig.from_settings(settings)
    assert (cfg.batch_size, cfg.concurrency, cfg.max_attempts) == (10, 5, 5)
    assert (cfg.initial_retry_delay_seconds, cfg.max_retry_delay_seconds) == (5.0, 300.0)
    assert settings.webhook_worker_enabled is False


def test_sanitize_error_bounded():
    text = sanitize_error(ValueError("x" * 5000))
    assert len(text) <= 1000


# --------------------------------------------------------------------- #
# Dispatcher: installation lifecycle events (via worker run_once)
# --------------------------------------------------------------------- #


async def test_created_with_known_installation_completes_and_refreshes(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(session_factory, payload={
        "action": "created",
        "installation": {"id": GID, "account": {"login": "acme-new", "type": "User"}},
    })
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"
    assert row.completed_at is not None and row.claim_expires_at is None
    inst_row = await _load(session_factory, GitHubInstallation, inst.id)
    assert inst_row.account_login == "acme-new" and inst_row.account_type == "User"
    assert inst_row.organization_id == org.id


async def test_created_unknown_installation_ignored_never_associated(session_factory):
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(session_factory, gid=999999)
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "installation_not_associated" in (row.last_error or "")
    async with session_factory() as s:
        rows = list((await s.execute(select(GitHubInstallation))).scalars().all())
    assert rows == []  # a webhook alone never creates an association


async def test_deleted_suspends_then_deletes_and_invalidates_token(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, stub = _services(FakeClient())
    worker = _worker(session_factory, dispatcher)

    suspend = await _receipt(session_factory, payload={"action": "suspend", "installation": {"id": GID}})
    await worker.run_once()
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == SUSPENDED
    assert stub.invalidated == [GID]
    assert (await _load(session_factory, GitHubWebhookReceipt, suspend.id)).processing_status == "completed"

    unsuspend = await _receipt(session_factory, payload={"action": "unsuspend", "installation": {"id": GID}})
    await worker.run_once()
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == ACTIVE

    deleted = await _receipt(session_factory, payload={"action": "deleted", "installation": {"id": GID}})
    await worker.run_once()
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == DELETED
    assert (await _load(session_factory, GitHubWebhookReceipt, deleted.id)).processing_status == "completed"


async def test_suspend_unknown_installation_ignored(session_factory):
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(
        session_factory, gid=31337,
        payload={"action": "suspend", "installation": {"id": 31337}},
    )
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "unknown_installation" in (row.last_error or "")


# --------------------------------------------------------------------- #
# Dispatcher: installation_repositories via existing sync service
# --------------------------------------------------------------------- #


async def test_repositories_added_syncs_under_trusted_tenant(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    client = FakeClient(repos=[_repo(1, "a"), _repo(2, "b")])
    dispatcher, _ = _services(client)
    receipt = await _receipt(session_factory, event="installation_repositories", payload={
        "action": "added", "installation": {"id": GID},
        "repositories_added": [{"id": 1, "name": "a", "full_name": "acme/a", "default_branch": "main", "private": False}],
        "repositories_removed": [],
    })
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"
    async with session_factory() as s:
        repos = list((await s.execute(select(Repository))).scalars().all())
    assert {r.github_repository_id for r in repos} == {1, 2}
    assert all(r.organization_id == org.id and r.github_installation_id == inst.id for r in repos)


async def test_repositories_removed_deactivates_via_sync(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    async with session_factory() as s:
        for rid in (1, 2):
            s.add(Repository(
                organization_id=org.id, github_installation_id=inst.id, github_repository_id=rid,
                name=f"r{rid}", full_name=f"acme/r{rid}", default_branch="main",
                is_private=False, repository_status=ACTIVE,
            ))
        await s.commit()
    # GitHub now reports only repo 1.
    dispatcher, _ = _services(FakeClient(repos=[_repo(1, "r1")]))
    receipt = await _receipt(session_factory, event="installation_repositories", payload={
        "action": "removed", "installation": {"id": GID},
        "repositories_added": [],
        "repositories_removed": [{"id": 2, "name": "r2", "full_name": "acme/r2", "default_branch": "main", "private": False}],
    })
    await _worker(session_factory, dispatcher).run_once()
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt.id)).processing_status == "completed"
    async with session_factory() as s:
        repos = {r.github_repository_id: r for r in (await s.execute(select(Repository))).scalars().all()}
    assert repos[1].repository_status == ACTIVE
    assert repos[2].repository_status == "inactive"  # never deleted


async def test_repositories_event_unknown_installation_ignored_no_writes(session_factory):
    org = await _org(session_factory)
    other = await _installation(session_factory, org.id, github_id=777)
    client = FakeClient(repos=[_repo(9, "x")])
    dispatcher, _ = _services(client)
    receipt = await _receipt(session_factory, event="installation_repositories", gid=424242, payload={
        "action": "added", "installation": {"id": 424242},
        "repositories_added": [{"id": 9}], "repositories_removed": [],
    })
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert client.list_calls == 0  # GitHub never called for an unknown installation
    async with session_factory() as s:
        assert list((await s.execute(select(Repository))).scalars().all()) == []
        inst_row = await s.get(GitHubInstallation, other.id)
        assert inst_row.installation_status == ACTIVE  # other tenant untouched


async def test_tenant_isolation_repo_conflict_is_permanent_failure(session_factory):
    org_a = await _org(session_factory, "org-a")
    org_b = await _org(session_factory, "org-b")
    inst_b = await _installation(session_factory, org_b.id, github_id=777)
    async with session_factory() as s:
        s.add(Repository(
            organization_id=org_b.id, github_installation_id=inst_b.id, github_repository_id=1,
            name="a", full_name="acme/a", default_branch="main", is_private=False, repository_status=ACTIVE,
        ))
        await s.commit()
    await _installation(session_factory, org_a.id, github_id=GID)
    dispatcher, _ = _services(FakeClient(repos=[_repo(1, "a")]))
    receipt = await _receipt(session_factory, event="installation_repositories", payload={
        "action": "added", "installation": {"id": GID},
        "repositories_added": [{"id": 1}], "repositories_removed": [],
    })
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "failed"  # ownership conflict: permanent, no retry
    assert "repository_ownership_conflict" in (row.last_error or "")
    async with session_factory() as s:
        repo = (await s.execute(select(Repository))).scalar_one()
        assert repo.organization_id == org_b.id  # untouched


# --------------------------------------------------------------------- #
# Unsupported / malformed
# --------------------------------------------------------------------- #


@pytest.mark.parametrize("event,payload", [
    ("ping", {"zen": "hi"}),
    ("pull_request", {"action": "opened", "installation": {"id": GID}}),
    ("push", {"ref": "refs/heads/main"}),
    ("installation", {"action": "mystery_action", "installation": {"id": GID}}),
])
async def test_unsupported_events_ignored_not_retried(session_factory, event, payload):
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(session_factory, event=event, payload=payload)
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert row.attempt_count == 1
    assert "unsupported" in (row.last_error or "")


async def test_missing_installation_id_is_permanent_failure(session_factory):
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(
        session_factory, event="installation", gid=None,
        payload={"action": "deleted"},
    )
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "failed"
    assert "missing_installation_id" in (row.last_error or "")


# --------------------------------------------------------------------- #
# Retry scheduling, exhaustion, stale recovery, isolation, shutdown
# --------------------------------------------------------------------- #


async def test_transient_failure_schedules_retry_with_backoff(session_factory):
    org = await _org(session_factory)
    await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient(error=GitHubTransientError("GitHub down")))
    receipt = await _receipt(session_factory, event="installation_repositories", payload={
        "action": "added", "installation": {"id": GID},
        "repositories_added": [{"id": 1}], "repositories_removed": [],
    })
    before = datetime.now(UTC)
    await _worker(session_factory, dispatcher).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "retry"
    assert row.attempt_count == 1
    assert row.next_retry_at is not None
    next_retry = row.next_retry_at
    if next_retry.tzinfo is None:  # SQLite stores naive UTC datetimes
        next_retry = next_retry.replace(tzinfo=UTC)
    delta = (next_retry - before).total_seconds()
    assert 4.0 <= delta <= 6.0  # initial delay 5s
    assert "TransientProcessingError" in (row.last_error or "")
    assert row.claim_expires_at is None  # lease released while waiting


async def test_max_attempts_exhaustion_marks_failed(session_factory):
    org = await _org(session_factory)
    await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient(error=GitHubTransientError("still down")))
    receipt = await _receipt(
        session_factory, event="installation_repositories",
        attempt_count=1, max_attempts=2,
        payload={"action": "added", "installation": {"id": GID},
                 "repositories_added": [{"id": 1}], "repositories_removed": []},
    )
    worker = _worker(session_factory, dispatcher, max_attempts=2)
    await worker.run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "failed"
    assert row.attempt_count == 2
    assert row.next_retry_at is None and row.completed_at is not None


async def test_stale_processing_row_is_recovered(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(
        session_factory, processing_status="processing", attempt_count=1,
        claimed_by="dead-worker",
        claim_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        processing_started_at=datetime.now(UTC) - timedelta(minutes=10),
        payload={"action": "suspend", "installation": {"id": GID}},
    )
    await _worker(session_factory, dispatcher).run_once()
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == SUSPENDED
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"
    assert row.attempt_count == 2


async def test_active_lease_row_is_not_claimed(session_factory):
    dispatcher, _ = _services(FakeClient())
    await _receipt(
        session_factory, processing_status="processing", attempt_count=1,
        claimed_by="other-worker",
        claim_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        payload={"action": "suspend", "installation": {"id": GID}},
    )
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 0


async def test_worker_exception_isolation_bad_receipt_does_not_block_good(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient())
    bad = await _receipt(session_factory, event="installation", gid=None, payload={"action": "deleted"})
    good = await _receipt(session_factory, payload={"action": "suspend", "installation": {"id": GID}})
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 2
    assert (await _load(session_factory, GitHubWebhookReceipt, bad.id)).processing_status == "failed"
    assert (await _load(session_factory, GitHubWebhookReceipt, good.id)).processing_status == "completed"
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == SUSPENDED


async def test_unexpected_handler_exception_is_retry_not_worker_crash(session_factory):
    class BoomDispatcher:
        async def dispatch(self, session, receipt):
            raise RuntimeError("boom with secret-looking text token=abc")

    receipt = await _receipt(session_factory)
    worker = _worker(session_factory, BoomDispatcher())  # type: ignore[arg-type]
    assert await worker.run_once() == 1  # no exception escapes
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "retry"
    assert "RuntimeError" in (row.last_error or "")


async def test_duplicate_processing_prevention_second_run_processes_nothing(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, stub = _services(FakeClient())
    receipt = await _receipt(session_factory, payload={"action": "deleted", "installation": {"id": GID}})
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 1
    assert await worker.run_once() == 0  # terminal row never re-claimed
    assert stub.invalidated == [GID]  # handler ran exactly once
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt.id)).attempt_count == 1


async def test_graceful_shutdown_stops_poll_loop(session_factory):
    dispatcher, _ = _services(FakeClient())
    worker = _worker(session_factory, dispatcher, poll_interval_seconds=0.05)
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.15)
    worker.request_stop()
    await asyncio.wait_for(task, timeout=5)
    assert task.done() and task.exception() is None


async def test_run_forever_processes_then_stops_on_request(session_factory):
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id)
    dispatcher, _ = _services(FakeClient())
    receipt = await _receipt(session_factory, payload={"action": "suspend", "installation": {"id": GID}})
    worker = _worker(session_factory, dispatcher, poll_interval_seconds=0.05)
    task = asyncio.create_task(worker.run_forever())
    deadline = datetime.now(UTC) + timedelta(seconds=10)
    row = None
    while datetime.now(UTC) < deadline:
        row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
        if row.processing_status == "completed":
            break
        await asyncio.sleep(0.05)
    worker.request_stop()
    await asyncio.wait_for(task, timeout=5)
    assert row is not None and row.processing_status == "completed"
    assert (await _load(session_factory, GitHubInstallation, inst.id)).installation_status == SUSPENDED


async def test_claim_batch_skips_future_retry_and_exhausted_rows(session_factory):
    dispatcher, _ = _services(FakeClient())
    future = await _receipt(
        session_factory, processing_status="retry", attempt_count=1,
        next_retry_at=datetime.now(UTC) + timedelta(hours=1),
        payload={"action": "suspend", "installation": {"id": GID}},
    )
    exhausted = await _receipt(
        session_factory, attempt_count=5, max_attempts=5,
        payload={"action": "suspend", "installation": {"id": GID}},
    )
    worker = _worker(session_factory, dispatcher)
    assert await worker.run_once() == 0
    assert (await _load(session_factory, GitHubWebhookReceipt, future.id)).processing_status == "retry"
    assert (await _load(session_factory, GitHubWebhookReceipt, exhausted.id)).processing_status == "received"
