"""Tests: pull request file ingestion (Task 3).

Unit coverage with mocked GitHub responses through the existing token
service and worker. PostgreSQL constraints and JSONB are covered in
tests/integration and are NOT claimed here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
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
    GitHubInstallationClient,
    GitHubPullRequestData,
    GitHubPullRequestFileData,
    GitHubPullRequestFilesResult,
    MAX_PR_FILES,
)
from codescope.integrations.github_app.errors import (
    GitHubAuthError,
    GitHubRateLimitError,
    GitHubTransientError,
)
from codescope.services.github_installations import ACTIVE
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_worker import WebhookWorker, WorkerConfig
from tests.unit.test_pull_request_webhooks import (
    GID,
    RID,
    FakePRClient,
    StubTokenService,
    _all_prs,
    _installation,
    _org,
    _pr_payload,
    _receipt,
    _repository,
    _setup,
)

pytest.importorskip("aiosqlite")

PR_NODE = "PR_kwDO0001"
PR_NUMBER = 7


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/prf.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    yield factory
    await engine.dispose()


async def _all_files(factory):
    async with factory() as s:
        return list((await s.execute(select(PullRequestFile))).scalars().all())


def _worker_with(factory, client) -> WebhookWorker:
    dispatcher = WebhookDispatcher(
        StubTokenService(),  # type: ignore[arg-type]
        client_factory=lambda token: client,
    )
    return WebhookWorker(factory, dispatcher, WorkerConfig())


# --------------------------------------------------------------------- #
# Client parsing, pagination, large PR and error handling (mocked HTTP)
# --------------------------------------------------------------------- #


def _http_client(handler, *, retries: int = 0) -> GitHubInstallationClient:
    async def _no_sleep(_seconds: float) -> None:
        return None

    return GitHubInstallationClient(
        installation_token="test-token",
        api_base_url="https://api.github.com",
        api_version="2022-11-28",
        transport=httpx.MockTransport(handler),
        max_transient_retries=retries,
        sleep=_no_sleep,
    )


async def test_client_get_pull_request_parses_details() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/acme/repo/pulls/7"
        return httpx.Response(200, json={
            "node_id": PR_NODE, "number": 7, "title": "Add feature",
            "state": "open", "merged": False, "draft": True,
            "head": {"ref": "feature-x", "sha": "abc123"},
            "base": {"ref": "main", "sha": "base0001"},
            "changed_files": 3,
        })

    client = _http_client(handler)
    try:
        details = await client.get_pull_request("acme/repo", 7)
    finally:
        await client.aclose()
    assert details.github_pr_id == PR_NODE
    assert details.github_pr_number == 7
    assert details.head_sha == "abc123" and details.base_sha == "base0001"
    assert details.changed_files == 3
    assert details.draft is True


async def test_client_files_pagination_and_rename_missing_patch() -> None:
    pages_seen: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        pages_seen.append(page)
        if page == 1:
            items = [
                {"filename": f"src/f{i}.py", "status": "modified", "additions": 1,
                 "deletions": 0, "changes": 1, "patch": "@@ x @@"}
                for i in range(100)
            ]
            link = '<https://api.github.com/repos/acme/repo/pulls/7/files?per_page=100&page=2>; rel="next"'
            return httpx.Response(200, json=items, headers={"Link": link})
        return httpx.Response(200, json=[
            {"filename": "src/new_name.py", "status": "renamed", "additions": 0,
             "deletions": 0, "changes": 0, "previous_filename": "src/old_name.py"},
            {"filename": "bin.dat", "status": "added", "additions": 0,
             "deletions": 0, "changes": 0},
        ])

    client = _http_client(handler)
    try:
        result = await client.list_pull_request_files("acme/repo", 7)
    finally:
        await client.aclose()
    assert pages_seen == [1, 2]
    assert len(result.files) == 102
    assert result.truncated is False
    renamed = result.files[100]
    assert renamed.status == "renamed" and renamed.previous_filename == "src/old_name.py"
    assert renamed.patch is None
    assert result.files[101].patch is None


async def test_client_files_expected_total_flags_truncation() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[
            {"filename": "a.py", "status": "added", "additions": 1,
             "deletions": 0, "changes": 1, "patch": "@@"},
        ])

    client = _http_client(handler)
    try:
        result = await client.list_pull_request_files("acme/repo", 7, expected_total=5)
    finally:
        await client.aclose()
    assert len(result.files) == 1
    assert result.truncated is True
    assert result.expected_total == 5


async def test_client_files_partial_failure_raises_no_partial_result() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        if page == 1:
            items = [
                {"filename": f"f{i}.py", "status": "modified", "additions": 1,
                 "deletions": 0, "changes": 1, "patch": "@@"}
                for i in range(100)
            ]
            link = '<https://api.github.com/x>; rel="next"'
            return httpx.Response(200, json=items, headers={"Link": link})
        return httpx.Response(503, json={})

    client = _http_client(handler, retries=1)
    try:
        with pytest.raises(GitHubTransientError):
            await client.list_pull_request_files("acme/repo", 7)
    finally:
        await client.aclose()


async def test_client_files_rate_limit_and_auth_errors() -> None:
    async def rate_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={}, headers={"Retry-After": "45"})

    client = _http_client(rate_handler)
    try:
        with pytest.raises(GitHubRateLimitError) as exc:
            await client.list_pull_request_files("acme/repo", 7)
        assert exc.value.retry_after_seconds == 45.0
    finally:
        await client.aclose()

    async def auth_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    client = _http_client(auth_handler)
    try:
        with pytest.raises(GitHubAuthError):
            await client.list_pull_request_files("acme/repo", 7)
    finally:
        await client.aclose()


async def test_client_large_pr_stops_at_github_cap() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        # Every page is full; the client must stop at MAX_PR_FILES pages.
        items = [
            {"filename": f"f{request.url.params.get('page')}_{i}.py", "status": "modified",
             "additions": 1, "deletions": 0, "changes": 1, "patch": "@@"}
            for i in range(100)
        ]
        return httpx.Response(200, json=items)

    client = _http_client(handler)
    try:
        result = await client.list_pull_request_files("acme/repo", 7)
    finally:
        await client.aclose()
    assert result.truncated is True
    assert len(result.files) == MAX_PR_FILES


@pytest.mark.parametrize("body", [
    [{"filename": "a.py"}],  # missing fields
    {"files": []},  # not a list
    [{"filename": "a.py", "status": "added", "additions": -1, "deletions": 0, "changes": 0}],
])
async def test_client_files_malformed_bodies_raise_transient(body) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = _http_client(handler)
    try:
        with pytest.raises(GitHubTransientError):
            await client.list_pull_request_files("acme/repo", 7)
    finally:
        await client.aclose()


# --------------------------------------------------------------------- #
# Worker ingestion: persistence, idempotency, sync state
# --------------------------------------------------------------------- #


async def test_opened_ingests_files_complete(session_factory):
    org, inst, repo = await _setup(session_factory)
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    worker = _worker_with(session_factory, FakePRClient())
    assert await worker.run_once() == 1

    async with session_factory() as s:
        stored = await s.get(GitHubWebhookReceipt, receipt.id)
        assert stored.processing_status == "completed"
        pr = (await s.execute(select(PullRequest))).scalar_one()
        assert pr.files_sync_state == "complete"
        assert pr.files_stored_count == 2
        assert pr.files_expected_total == 2
        assert pr.files_synced_head_sha == "abc123"
        assert pr.files_synced_at is not None

    files = await _all_files(session_factory)
    assert {f.filename for f in files} == {"src/app.py", "src/new.py"}
    by_name = {f.filename: f for f in files}
    assert by_name["src/app.py"].status == "modified"
    assert by_name["src/app.py"].additions == 10 and by_name["src/app.py"].deletions == 2
    assert by_name["src/app.py"].patch is not None
    assert by_name["src/app.py"].patch_missing is False
    assert by_name["src/app.py"].commit_sha == "abc123"
    assert by_name["src/app.py"].organization_id == org.id
    assert by_name["src/app.py"].pull_request_id == pr.id


async def test_synchronize_updates_files_and_deletes_removed(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1

    details2 = GitHubPullRequestData(
        github_pr_id=PR_NODE, github_pr_number=PR_NUMBER, title="Add feature",
        state="open", merged=False, draft=False, head_ref="feature-x",
        head_sha="def456", base_ref="main", base_sha="base0001", changed_files=2,
    )
    files2 = GitHubPullRequestFilesResult(
        files=[
            GitHubPullRequestFileData(
                filename="src/app.py", status="modified", additions=20,
                deletions=3, changes=23, patch="@@ v2 @@",
            ),
            GitHubPullRequestFileData(
                filename="src/renamed.py", status="renamed", additions=0,
                deletions=0, changes=0, previous_filename="src/new.py",
            ),
        ],
        truncated=False, expected_total=2,
    )
    client2 = FakePRClient(details=details2, files_result=files2)
    receipt2 = await _receipt(
        session_factory, _pr_payload("synchronize", head_sha="def456")
    )
    assert await _worker_with(session_factory, client2).run_once() == 1

    files = await _all_files(session_factory)
    assert {f.filename for f in files} == {"src/app.py", "src/renamed.py"}
    by_name = {f.filename: f for f in files}
    assert by_name["src/app.py"].additions == 20
    assert by_name["src/app.py"].commit_sha == "def456"
    assert by_name["src/renamed.py"].status == "renamed"
    assert by_name["src/renamed.py"].previous_filename == "src/new.py"
    # Renamed file has no patch: ingestion is partial, recorded explicitly.
    async with session_factory() as s:
        pr = (await s.execute(select(PullRequest))).scalar_one()
        assert pr.files_sync_state == "partial"
        assert pr.files_synced_head_sha == "def456"
        assert pr.head_sha == "def456"


async def test_duplicate_synchronize_is_idempotent(session_factory):
    await _setup(session_factory)
    for _ in range(2):
        await _receipt(session_factory, _pr_payload("synchronize"))
        assert await _worker_with(session_factory, FakePRClient()).run_once() == 1
    files = await _all_files(session_factory)
    assert len(files) == 2
    prs = await _all_prs(session_factory)
    assert len(prs) == 1
    assert prs[0].files_stored_count == 2


async def test_missing_patches_mark_partial_not_complete(session_factory):
    await _setup(session_factory)
    client = FakePRClient(
        details=GitHubPullRequestData(
            github_pr_id=PR_NODE, github_pr_number=PR_NUMBER, title="Add feature",
            state="open", merged=False, draft=False, head_ref="feature-x",
            head_sha="abc123", base_ref="main", base_sha="base0001", changed_files=1,
        ),
        files_result=GitHubPullRequestFilesResult(
            files=[
                GitHubPullRequestFileData(
                    filename="bin.dat", status="added", additions=0,
                    deletions=0, changes=0, patch=None,
                ),
            ],
            truncated=False, expected_total=1,
        ),
    )
    await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, client).run_once() == 1

    files = await _all_files(session_factory)
    assert len(files) == 1
    assert files[0].patch is None and files[0].patch_missing is True
    pr = (await _all_prs(session_factory))[0]
    assert pr.files_sync_state == "partial"


async def test_truncated_listing_marks_truncated_and_keeps_existing(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1
    before = {f.filename for f in await _all_files(session_factory)}
    assert before == {"src/app.py", "src/new.py"}

    truncated_client = FakePRClient(
        files_result=GitHubPullRequestFilesResult(
            files=[
                GitHubPullRequestFileData(
                    filename="src/only.py", status="added", additions=1,
                    deletions=0, changes=1, patch="@@",
                ),
            ],
            truncated=True, expected_total=5000,
        ),
    )
    await _receipt(session_factory, _pr_payload("synchronize", head_sha="def999"))
    assert await _worker_with(session_factory, truncated_client).run_once() == 1

    pr = (await _all_prs(session_factory))[0]
    assert pr.files_sync_state == "truncated"
    assert pr.files_expected_total == 5000
    # Truncated sync must not delete files it never saw.
    names = {f.filename for f in await _all_files(session_factory)}
    assert {"src/app.py", "src/new.py"} <= names
    assert "src/only.py" in names


async def test_closed_event_does_not_fetch_files(session_factory):
    await _setup(session_factory)
    client = FakePRClient()
    receipt = await _receipt(session_factory, _pr_payload("closed", merged=True))
    assert await _worker_with(session_factory, client).run_once() == 1
    assert client.details_calls == 0 and client.files_calls == 0
    assert await _all_files(session_factory) == []
    pr = (await _all_prs(session_factory))[0]
    assert pr.state == "closed" and pr.merged is True
    assert pr.files_sync_state == "pending"


async def test_reopened_ingests_files(session_factory):
    await _setup(session_factory)
    await _receipt(session_factory, _pr_payload("closed", merged=True))
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1
    assert (await _all_prs(session_factory))[0].files_sync_state == "pending"

    client = FakePRClient()
    await _receipt(session_factory, _pr_payload("reopened"))
    assert await _worker_with(session_factory, client).run_once() == 1
    assert client.files_calls == 1
    assert len(await _all_files(session_factory)) == 2
    pr = (await _all_prs(session_factory))[0]
    assert pr.state == "open" and pr.files_sync_state == "complete"


async def test_rate_limit_retries_without_storing_files(session_factory):
    await _setup(session_factory)
    client = FakePRClient(error=GitHubRateLimitError("limited", retry_after_seconds=30))
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, client).run_once() == 1

    assert await _all_files(session_factory) == []
    async with session_factory() as s:
        row = await s.get(GitHubWebhookReceipt, receipt.id)
        assert row.processing_status == "retry"
        assert "github_rate_limited" in (row.last_error or "")
        # PR metadata from the webhook is rolled back with the attempt.
        assert list((await s.execute(select(PullRequest))).scalars().all()) == []


async def test_auth_failure_is_permanent_failure(session_factory):
    await _setup(session_factory)
    client = FakePRClient(error=GitHubAuthError("bad credentials"))
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, client).run_once() == 1

    async with session_factory() as s:
        row = await s.get(GitHubWebhookReceipt, receipt.id)
        assert row.processing_status == "failed"
        assert "github_permanent_error" in (row.last_error or "")
    assert await _all_files(session_factory) == []


async def test_partial_api_failure_writes_nothing_then_retry_succeeds(session_factory):
    await _setup(session_factory)
    failing = FakePRClient(error=GitHubTransientError("GitHub down"))
    receipt = await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, failing).run_once() == 1

    async with session_factory() as s:
        row = await s.get(GitHubWebhookReceipt, receipt.id)
        assert row.processing_status == "retry"
    assert await _all_files(session_factory) == []
    assert await _all_prs(session_factory) == []

    async with session_factory() as s:
        stored = await s.get(GitHubWebhookReceipt, receipt.id)
        stored.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()

    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1
    async with session_factory() as s:
        row = await s.get(GitHubWebhookReceipt, receipt.id)
        assert row.processing_status == "completed"
    assert len(await _all_files(session_factory)) == 2


async def test_stale_processing_pr_files_receipt_recovered(session_factory):
    await _setup(session_factory)
    receipt = await _receipt(
        session_factory, _pr_payload("opened"),
        processing_status="processing", attempt_count=1,
        claimed_by="dead-worker",
        claim_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        processing_started_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1
    async with session_factory() as s:
        row = await s.get(GitHubWebhookReceipt, receipt.id)
        assert row.processing_status == "completed"
        assert row.attempt_count == 2
    assert len(await _all_files(session_factory)) == 2


async def test_tenant_isolation_files_stay_with_their_org(session_factory):
    org_a, inst_a, repo_a = await _setup(session_factory, slug="org-a")
    await _receipt(session_factory, _pr_payload("opened"))
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1

    org_b = await _org(session_factory, "org-b")
    inst_b = await _installation(session_factory, org_b.id, github_id=777)
    repo_b = await _repository(session_factory, org_b.id, inst_b.id, github_id=2002)
    payload_b = _pr_payload("synchronize", head_sha="evil00")
    payload_b["repository"]["id"] = 2002
    payload_b["installation"] = {"id": 777}
    receipt_b = await _receipt(session_factory, payload_b, gid=777)
    assert await _worker_with(session_factory, FakePRClient()).run_once() == 1

    async with session_factory() as s:
        row_b = await s.get(GitHubWebhookReceipt, receipt_b.id)
        assert row_b.processing_status == "failed"
        files = list((await s.execute(select(PullRequestFile))).scalars().all())
        assert len(files) == 2
        assert all(f.organization_id == org_a.id for f in files)
        prs = list((await s.execute(select(PullRequest))).scalars().all())
        assert len(prs) == 1 and prs[0].organization_id == org_a.id
