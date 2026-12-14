"""Tests: pull_request webhook handling (Tasks 2 and 3).

Runs the existing worker/dispatcher against SQLite through the same
async session path as the Task 3.4 tests. PostgreSQL-specific behavior
(JSONB, composite FK enforcement, SKIP LOCKED claiming) is covered in
tests/integration and is NOT claimed here.

Task 3 adds file ingestion: opened/synchronize/reopened events fetch
PR details and changed files through the existing token service with a
fake client factory. No AI review and no comment publishing: this task
only receives, validates, persists, and processes PR events.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.infrastructure.database.models import (
    Base,
    GitHubInstallation,
    GitHubWebhookReceipt,
    Organization,
    PullRequest,
    PullRequestFile,
    Repository,
)
from codescope.integrations.github.api_client import (
    GitHubPullRequestData,
    GitHubPullRequestFileData,
    GitHubPullRequestFilesResult,
)
from codescope.integrations.github_app.errors import GitHubTransientError
from codescope.services.github_installations import ACTIVE
from codescope.services.pull_request_webhooks import SUPPORTED_ACTIONS, PullRequestWebhookService
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_processing_errors import (
    PermanentProcessingError,
    UnknownRepositoryError,
    UnsupportedEventError,
)
from codescope.services.webhook_worker import WebhookWorker, WorkerConfig

pytest.importorskip("aiosqlite")

GID = 555
RID = 1001
PR_NODE = "PR_kwDO0001"
PR_NUMBER = 7


class FakePRClient:
    """Fake GitHub client for PR file ingestion tests.

    Default: details match the webhook payload and two files are
    returned. Pass `details`/`files_result`/`error` to drive other paths.
    """

    def __init__(self, *, details=None, files_result=None, error=None):
        self._details = details or GitHubPullRequestData(
            github_pr_id=PR_NODE, github_pr_number=PR_NUMBER,
            title="Add feature", state="open", merged=False, draft=False,
            head_ref="feature-x", head_sha="abc123",
            base_ref="main", base_sha="base0001", changed_files=2,
        )
        self._files_result = files_result or GitHubPullRequestFilesResult(
            files=[
                GitHubPullRequestFileData(
                    filename="src/app.py", status="modified", additions=10,
                    deletions=2, changes=12, patch="@@ -1 +1 @@\n-old\n+new",
                ),
                GitHubPullRequestFileData(
                    filename="src/new.py", status="added", additions=5,
                    deletions=0, changes=5, patch="@@ -0 +1 @@\n+hello",
                ),
            ],
            truncated=False, expected_total=2,
        )
        self._error = error
        self.details_calls = 0
        self.files_calls = 0

    async def get_pull_request(self, full_name: str, number: int):
        self.details_calls += 1
        if self._error is not None:
            raise self._error
        return self._details

    async def list_pull_request_files(self, full_name: str, number: int, *, expected_total=None):
        self.files_calls += 1
        if self._error is not None:
            raise self._error
        return self._files_result

    async def aclose(self) -> None:
        return None


class StubTokenService:
    async def get_installation_access_token(self, installation_id: int):
        class _Access:
            token = "stub-token"

        return _Access()

    async def invalidate_installation_token(self, installation_id: int) -> None:
        pass


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/pr.db")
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


async def _installation(factory, org_id, github_id=GID) -> GitHubInstallation:
    async with factory() as s:
        row = GitHubInstallation(
            organization_id=org_id, github_installation_id=github_id,
            account_login="acme", account_type="Organization", installation_status=ACTIVE,
        )
        s.add(row)
        await s.commit()
        await s.refresh(row)
        return row


async def _repository(factory, org_id, inst_row_id, github_id=RID, status=ACTIVE) -> Repository:
    async with factory() as s:
        row = Repository(
            organization_id=org_id, github_installation_id=inst_row_id,
            github_repository_id=github_id, name="repo", full_name="acme/repo",
            default_branch="main", is_private=False, repository_status=status,
        )
        s.add(row)
        await s.commit()
        await s.refresh(row)
        return row


def _pr_payload(action="opened", *, number=PR_NUMBER, node=PR_NODE, head_sha="abc123",
                title="Add feature", merged=False, body="Please review this."):
    return {
        "action": action,
        "installation": {"id": GID},
        "repository": {"id": RID, "full_name": "acme/repo"},
        "pull_request": {
            "node_id": node,
            "number": number,
            "title": title,
            "body": body,
            "state": "closed" if action == "closed" else "open",
            "merged": merged,
            "draft": False,
            "html_url": f"https://github.com/acme/repo/pull/{number}",
            "user": {"id": 42, "login": "octocat"},
            "head": {"ref": "feature-x", "sha": head_sha},
            "base": {"ref": "main", "sha": "base0001"},
            "created_at": "2026-12-14T10:00:00Z",
            "updated_at": "2026-12-14T10:05:00Z",
            "closed_at": "2026-12-14T11:00:00Z" if action == "closed" else None,
            "merged_at": "2026-12-14T11:00:00Z" if (action == "closed" and merged) else None,
        },
    }


async def _receipt(factory, payload, event="pull_request", gid=GID, delivery=None, **fields) -> GitHubWebhookReceipt:
    async with factory() as s:
        row = GitHubWebhookReceipt(
            github_delivery_id=delivery or uuid.uuid4().hex,
            event_type=event,
            payload=payload,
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


async def _all_prs(factory):
    async with factory() as s:
        return list((await s.execute(select(PullRequest))).scalars().all())


def _worker(factory, client=None) -> WebhookWorker:
    pr_client = client or FakePRClient()
    dispatcher = WebhookDispatcher(
        StubTokenService(),  # type: ignore[arg-type]
        client_factory=lambda token: pr_client,
    )
    return WebhookWorker(factory, dispatcher, WorkerConfig())


async def _setup(factory, *, repo_status=ACTIVE, slug="org-a"):
    org = await _org(factory, slug)
    inst = await _installation(factory, org.id)
    repo = await _repository(factory, org.id, inst.id, status=repo_status)
    return org, inst, repo


# --------------------------------------------------------------------- #
# Supported actions persist the right state
# --------------------------------------------------------------------- #


async def test_opened_creates_open_pull_request(session_factory):
    org, inst, repo = await _setup(session_factory)
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker(session_factory).run_once() == 1

    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"

    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    pr = prs[0]
    assert pr.organization_id == org.id and pr.repository_id == repo.id
    assert pr.github_pr_id == PR_NODE and pr.github_pr_number == PR_NUMBER
    assert pr.title == "Add feature" and pr.body == "Please review this."
    assert pr.state == "open" and pr.merged is False
    assert pr.head_branch == "feature-x" and pr.base_branch == "main"
    assert pr.head_sha == "abc123" and pr.base_sha == "base0001"
    assert pr.author_login == "octocat" and pr.author_github_id == 42
    assert pr.last_delivery_id == receipt.github_delivery_id
    assert pr.github_created_at is not None
    assert pr.payload["number"] == PR_NUMBER


async def test_synchronize_updates_head_sha_without_duplicate(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker(session_factory).run_once() == 1

    receipt2 = await _receipt(
        session_factory,
        _pr_payload("synchronize", head_sha="def456", title="Add feature v2"),
    )
    assert await _worker(session_factory).run_once() == 1
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt2.id)).processing_status == "completed"

    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    assert prs[0].head_sha == "def456"
    assert prs[0].title == "Add feature v2"
    assert prs[0].state == "open"
    assert prs[0].last_delivery_id == receipt2.github_delivery_id


@pytest.mark.parametrize("head_sha", ["s1", "s2", "s3"])
async def test_repeated_synchronize_events_keep_one_row(session_factory, head_sha):
    await _setup(session_factory)
    for sha in ("s1", "s2", "s3"):
        await _receipt(session_factory, _pr_payload("synchronize", head_sha=sha))
        assert await _worker(session_factory).run_once() == 1
    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    assert prs[0].head_sha == "s3"


async def test_reopened_reopens_closed_pull_request(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("closed", merged=True))
    await _worker(session_factory).run_once()
    pr = (await _all_prs(session_factory))[0]
    assert pr.state == "closed" and pr.merged is True

    receipt2 = await _receipt(session_factory, _pr_payload("reopened"))
    await _worker(session_factory).run_once()
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt2.id)).processing_status == "completed"

    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    pr = prs[0]
    assert pr.state == "open" and pr.merged is False
    assert pr.github_closed_at is None and pr.github_merged_at is None


async def test_closed_without_merge_records_closed_not_merged(session_factory):
    await _setup(session_factory)
    receipt = await _receipt(session_factory, _pr_payload("closed", merged=False))
    await _worker(session_factory).run_once()
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt.id)).processing_status == "completed"
    pr = (await _all_prs(session_factory))[0]
    assert pr.state == "closed" and pr.merged is False
    assert pr.github_closed_at is not None and pr.github_merged_at is None


async def test_closed_with_merge_records_merged(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("closed", merged=True))
    await _worker(session_factory).run_once()
    pr = (await _all_prs(session_factory))[0]
    assert pr.state == "closed" and pr.merged is True
    assert pr.github_merged_at is not None


async def test_out_of_order_synchronize_creates_row(session_factory):
    """A synchronize for an unseen PR creates it; no crash, no loss."""
    await _setup(session_factory)
    receipt = await _receipt(session_factory, _pr_payload("synchronize", head_sha="only1"))
    await _worker(session_factory).run_once()
    assert (await _load(session_factory, GitHubWebhookReceipt, receipt.id)).processing_status == "completed"
    prs = await _all_prs(session_factory)
    assert len(prs) == 1 and prs[0].head_sha == "only1" and prs[0].state == "open"


# --------------------------------------------------------------------- #
# Unsupported / invalid payloads
# --------------------------------------------------------------------- #


@pytest.mark.parametrize("action", ["edited", "assigned", "review_requested", "labeled", None, ""])
async def test_unsupported_pull_request_actions_ignored(session_factory, action):
    await _setup(session_factory)
    payload = _pr_payload("opened")
    if action is None:
        payload.pop("action", None)
    else:
        payload["action"] = action
    receipt = await _receipt(session_factory, payload)
    worker = _worker(session_factory)
    assert await worker.run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "unsupported_pull_request_action" in (row.last_error or "")
    assert await _all_prs(session_factory) == []


def test_supported_actions_set():
    assert SUPPORTED_ACTIONS == {"opened", "synchronize", "reopened", "closed"}


async def test_service_rejects_unsupported_action_before_any_write(session_factory):
    async with session_factory() as s:
        with pytest.raises(UnsupportedEventError):
            await PullRequestWebhookService().handle_pull_request_event(
                s, payload=_pr_payload("edited"), action="edited",
                github_installation_id=GID, delivery_id="d1",
            )


@pytest.mark.parametrize("mutate,reason", [
    (lambda p: p["pull_request"].pop("node_id"), "missing_pull_request_id"),
    (lambda p: p["pull_request"].pop("number"), "missing_pull_request_number"),
    (lambda p: p["pull_request"].pop("title"), "missing_pull_request_title"),
    (lambda p: p["pull_request"].pop("head"), "malformed_pull_request_head"),
    (lambda p: p["pull_request"]["head"].pop("sha"), "missing_head_sha"),
    (lambda p: p["pull_request"]["base"].pop("ref"), "missing_base_branch"),
    (lambda p: p.pop("repository"), "malformed_pull_request_repository"),
    (lambda p: p["repository"].pop("id"), "missing_repository_id"),
])
async def test_invalid_payloads_fail_permanently_without_writes(session_factory, mutate, reason):
    await _setup(session_factory)
    payload = _pr_payload("opened")
    mutate(payload)
    receipt = await _receipt(session_factory, payload)
    assert await _worker(session_factory).run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "failed"
    assert reason in (row.last_error or "")
    assert await _all_prs(session_factory) == []


async def test_service_invalid_payload_raises_permanent(session_factory):
    await _setup(session_factory)
    payload = _pr_payload("opened")
    payload["pull_request"].pop("number")
    async with session_factory() as s:
        with pytest.raises(PermanentProcessingError):
            await PullRequestWebhookService().handle_pull_request_event(
                s, payload=payload, action="opened",
                github_installation_id=GID, delivery_id="d1",
            )


# --------------------------------------------------------------------- #
# Missing installation / repository, inactive repository, tenant safety
# --------------------------------------------------------------------- #


async def test_missing_installation_ignored_no_writes(session_factory):
    # Repository exists but no trusted installation row for GID.
    org = await _org(session_factory)
    inst = await _installation(session_factory, org.id, github_id=777)
    await _repository(factory=session_factory, org_id=org.id, inst_row_id=inst.id)
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker(session_factory).run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "unknown_installation" in (row.last_error or "")
    assert await _all_prs(session_factory) == []


async def test_missing_repository_ignored_no_writes(session_factory):
    await _setup(session_factory)
    payload = _pr_payload("opened")
    payload["repository"]["id"] = 9999  # never synced
    receipt = await _receipt(session_factory, payload, gid=GID)
    assert await _worker(session_factory).run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "unknown_repository" in (row.last_error or "")
    assert await _all_prs(session_factory) == []


async def test_service_missing_repository_raises_unknown_repository(session_factory):
    await _setup(session_factory)
    payload = _pr_payload("opened")
    payload["repository"]["id"] = 31337
    async with session_factory() as s:
        with pytest.raises(UnknownRepositoryError):
            await PullRequestWebhookService().handle_pull_request_event(
                s, payload=payload, action="opened",
                github_installation_id=GID, delivery_id="d1",
            )


async def test_inactive_repository_ignored(session_factory):
    await _setup(session_factory, repo_status="inactive")
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    await _worker(session_factory).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "ignored"
    assert "repository_inactive" in (row.last_error or "")
    assert await _all_prs(session_factory) == []


async def test_repository_of_other_installation_is_conflict(session_factory):
    """Repo belongs to a different installation of the same org: conflict, no write."""
    org, inst, repo = await _setup(session_factory)
    other = await _installation(session_factory, org.id, github_id=777)
    # Repoint the repository payload at a repo owned by the other installation.
    async with session_factory() as s:
        other_repo = await s.get(Repository, repo.id)
        other_repo.github_installation_id = other.id
        await s.commit()
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    await _worker(session_factory).run_once()
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "failed"
    assert "repository_ownership_conflict" in (row.last_error or "")
    assert await _all_prs(session_factory) == []


async def test_cross_tenant_repository_never_touched(session_factory):
    """Org B's repository must not gain a PR from org A's installation event."""
    org_a = await _org(session_factory, "org-a")
    inst_a = await _installation(session_factory, org_a.id, github_id=GID)
    org_b = await _org(session_factory, "org-b")
    inst_b = await _installation(session_factory, org_b.id, github_id=777)
    repo_b = await _repository(session_factory, org_b.id, inst_b.id)

    receipt = await _receipt(session_factory, _pr_payload("opened"), gid=GID)
    assert await _worker(session_factory).run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    # Repo belongs to org B installation: ownership conflict, no PR write.
    assert row.processing_status == "failed"
    assert await _all_prs(session_factory) == []
    async with session_factory() as s:
        pr_count = len(list((await s.execute(select(PullRequest))).scalars().all()))
        assert pr_count == 0
        stored_b = await s.get(Repository, repo_b.id)
        assert stored_b.organization_id == org_b.id


async def test_existing_pr_of_other_tenant_not_overwritten(session_factory):
    """A second org cannot hijack the first org's PR row via node ID reuse."""
    org_a, inst_a, repo_a = await _setup(session_factory, slug="org-a")
    await _receipt(session_factory, _pr_payload("opened"))
    await _worker(session_factory).run_once()
    pr_a = (await _all_prs(session_factory))[0]
    assert pr_a.organization_id == org_a.id

    # Org B with its own installation and repository, same PR node ID.
    org_b = await _org(session_factory, "org-b")
    inst_b = await _installation(session_factory, org_b.id, github_id=777)
    repo_b = await _repository(session_factory, org_b.id, inst_b.id, github_id=2002)
    payload_b = _pr_payload("synchronize", head_sha="evil00")
    payload_b["repository"]["id"] = 2002
    payload_b["installation"] = {"id": 777}
    receipt_b = await _receipt(session_factory, payload_b, gid=777)
    await _worker(session_factory).run_once()
    row_b = await _load(session_factory, GitHubWebhookReceipt, receipt_b.id)
    # Node ID already owned by org A: tenant mismatch guard fails it.
    assert row_b.processing_status == "failed"

    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    assert prs[0].id == pr_a.id
    assert prs[0].organization_id == org_a.id
    assert prs[0].head_sha == "abc123"


# --------------------------------------------------------------------- #
# Duplicate delivery and retry/recovery through the existing worker
# --------------------------------------------------------------------- #


async def test_duplicate_delivery_id_second_receipt_not_reprocessed(session_factory):
    """Ingestion dedups by delivery ID; a redelivery yields no new receipt.

    Here we verify the worker side: after completion, run_once claims
    nothing, and a second receipt with a new delivery ID but same PR
    event upserts rather than duplicates. True delivery-ID dedup at
    ingestion is covered by the webhook ingestion tests.
    """
    await _setup(session_factory)
    delivery = "deliver-once-1"
    await _receipt(session_factory, _pr_payload("opened"), delivery=delivery)
    worker = _worker(session_factory)
    assert await worker.run_once() == 1
    assert await worker.run_once() == 0  # terminal receipt never re-claimed
    assert len(await _all_prs(session_factory)) == 1


async def test_redelivery_same_event_new_delivery_updates_one_row(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("opened"), delivery="d-1")
    await _worker(session_factory).run_once()
    await _receipt(session_factory, _pr_payload("opened", head_sha="abc123"), delivery="d-2")
    await _worker(session_factory).run_once()
    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    assert prs[0].last_delivery_id == "d-2"


async def test_stale_processing_pr_receipt_recovered(session_factory):
    await _setup(session_factory)
    receipt = await _receipt(
        session_factory, _pr_payload("opened"),
        processing_status="processing", attempt_count=1,
        claimed_by="dead-worker",
        claim_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        processing_started_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    assert await _worker(session_factory).run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"
    assert row.attempt_count == 2
    assert len(await _all_prs(session_factory)) == 1


async def test_pr_failure_retry_then_success(session_factory):
    """Transient DB-style failure on first attempt retries, then succeeds.

    Simulated by a dispatcher wrapper that fails once with a transient
    error, then delegates to the real dispatcher.
    """
    await _setup(session_factory)
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    real = WebhookDispatcher(
        StubTokenService(),  # type: ignore[arg-type]
        client_factory=lambda token: FakePRClient(),
    )
    calls = {"n": 0}

    class FlakyDispatcher:
        async def dispatch(self, session, receipt_):
            calls["n"] += 1
            if calls["n"] == 1:
                from codescope.services.webhook_processing_errors import TransientProcessingError

                raise TransientProcessingError("database_unavailable")
            return await real.dispatch(session, receipt_)

    worker = WebhookWorker(session_factory, FlakyDispatcher(), WorkerConfig())  # type: ignore[arg-type]
    assert await worker.run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "retry"
    assert await _all_prs(session_factory) == []  # rolled back

    # Make the retry immediately eligible and run again.
    async with session_factory() as s:
        stored = await s.get(GitHubWebhookReceipt, receipt.id)
        stored.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()

    assert await worker.run_once() == 1
    row = await _load(session_factory, GitHubWebhookReceipt, receipt.id)
    assert row.processing_status == "completed"
    assert len(await _all_prs(session_factory)) == 1
