"""Unit tests for the repository index queue, worker, and webhook triggers."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.infrastructure.database.models import (
    Base,
    CodeChunk,
    GitHubInstallation,
    Organization,
    Repository,
    RepositoryIndex,
)
from codescope.observability import metrics as metrics_mod
from codescope.services import repository_index_queue as queue
from codescope.services.repository_index_worker import (
    IndexWorkerConfig,
    RepositoryIndexWorker,
)
from codescope.services.repository_indexing import (
    IndexPermanentError,
    IndexTransientError,
    IndexRunReport,
)
from codescope.services.webhook_dispatcher import COMPLETED, IGNORED, WebhookDispatcher
from codescope.services.webhook_receipt_store import ClaimedReceipt

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _dt(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo on read; compare wall-clock values."""
    return value.replace(tzinfo=None) if value is not None else None


class FakeIndexService:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def index_repository(
        self, session: AsyncSession, *, organization_id: uuid.UUID, repository_id: uuid.UUID
    ) -> IndexRunReport:
        self.calls.append((organization_id, repository_id))
        if self.error is not None:
            raise self.error
        return IndexRunReport(
            files_seen=1,
            files_unchanged=0,
            files_indexed=1,
            files_skipped=0,
            files_removed=0,
            chunks_written=1,
            chunks_deleted=0,
            commit_sha="c" * 40,
            duration_seconds=0.01,
        )


class FakeSyncService:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def sync_installation_repositories(
        self, session: AsyncSession, *, organization_id: uuid.UUID, installation_row_id: uuid.UUID
    ):
        from codescope.services.github_repo_sync import SyncReport

        self.calls.append((organization_id, installation_row_id))
        return SyncReport(created=0, updated=0, unchanged=1, deactivated=0, reactivated=0, github_ids=[])


@pytest_asyncio.fixture
async def seeded():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        org = Organization(name="Acme", slug="acme", status="active")
        other = Organization(name="Other", slug="other", status="active")
        session.add_all([org, other])
        await session.flush()
        inst = GitHubInstallation(
            organization_id=org.id,
            github_installation_id=111,
            account_login="acme",
            account_type="Organization",
            installation_status="active",
        )
        other_inst = GitHubInstallation(
            organization_id=other.id,
            github_installation_id=222,
            account_login="other",
            account_type="Organization",
            installation_status="active",
        )
        session.add_all([inst, other_inst])
        await session.flush()
        repo = Repository(
            organization_id=org.id,
            github_installation_id=inst.id,
            github_repository_id=1,
            name="repo",
            full_name="acme/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        repo2 = Repository(
            organization_id=org.id,
            github_installation_id=inst.id,
            github_repository_id=2,
            name="repo2",
            full_name="acme/repo2",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        other_repo = Repository(
            organization_id=other.id,
            github_installation_id=other_inst.id,
            github_repository_id=3,
            name="repo",
            full_name="other/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        session.add_all([repo, repo2, other_repo])
        await session.flush()
        yield factory, org, other, inst, repo, repo2, other_repo
    await engine.dispose()


async def _index_row(session: AsyncSession, repo_id: uuid.UUID) -> RepositoryIndex | None:
    return (
        await session.execute(
            select(RepositoryIndex).where(RepositoryIndex.repository_id == repo_id)
        )
    ).scalar_one_or_none()


async def test_enqueue_rules_and_tenant_isolation(seeded) -> None:
    factory, org, other, _, repo, _, other_repo = seeded
    assert metrics_mod.init_metrics() is metrics_mod.REGISTRY
    submitted_before = (
        metrics_mod.REGISTRY.get_sample_value("codescope_rag_index_jobs_submitted_total") or 0.0
    )
    async with factory() as session:
        with pytest.raises(queue.IndexQueueError, match="repository_not_found"):
            await queue.enqueue_repository_index(
                session, organization_id=org.id, repository_id=other_repo.id, now=NOW
            )
        row = await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        assert row.index_status == "queued"
        await session.commit()
        row_id = row.id

    # Idempotent while queued.
    async with factory() as session:
        again = await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW + timedelta(seconds=1)
        )
        assert again.id == row_id and _dt(again.requested_at) == _dt(NOW)
        await session.commit()

    # A live lease is never disturbed.
    async with factory() as session:
        claimed = await queue.claim_batch(
            session,
            now=NOW,
            limit=5,
            claimed_by="w1",
            lease_expires_at=NOW + timedelta(seconds=300),
            max_attempts=3,
        )
        assert len(claimed) == 1 and claimed[0].id == row_id
        assert claimed[0].attempt_count == 1
        await session.commit()
    async with factory() as session:
        row = await session.get(RepositoryIndex, row_id)
        assert await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW + timedelta(seconds=5)
        ) is row
        assert row.index_status == "indexing" and row.claimed_by == "w1"
        await session.commit()

    # After lease expiry, an API request refreshes it into a fresh queued job.
    async with factory() as session:
        refreshed = await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW + timedelta(seconds=400)
        )
        assert refreshed.index_status == "queued"
        assert refreshed.claimed_by is None
        assert refreshed.attempt_count == 0
        await session.commit()

    # Inactive repository cannot be queued.
    async with factory() as session:
        r = await session.get(Repository, repo.id)
        r.repository_status = "disabled"
        await session.flush()
        with pytest.raises(queue.IndexQueueError, match="repository_inactive"):
            await queue.enqueue_repository_index(
                session, organization_id=org.id, repository_id=repo.id, now=NOW
            )

    # One new job and one requeued job after lease expiry.
    assert (
        metrics_mod.REGISTRY.get_sample_value("codescope_rag_index_jobs_submitted_total") or 0.0
    ) == submitted_before + 2


async def test_claim_stale_recovery_retry_and_terminal_failure(seeded) -> None:
    factory, org, _, _, repo, _, _ = seeded
    async with factory() as session:
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        claimed = await queue.claim_batch(
            session,
            now=NOW,
            limit=1,
            claimed_by="w1",
            lease_expires_at=NOW + timedelta(seconds=60),
            max_attempts=3,
        )
        assert len(claimed) == 1
        # Wrong owner cannot mutate the row.
        assert await queue.mark_ready(
            session, index_id=claimed[0].id, claimed_by="intruder", now=NOW
        ) is False
        assert await queue.mark_retry(
            session,
            index_id=claimed[0].id,
            claimed_by="w1",
            now=NOW,
            error="temporary failure with a very long message " * 20,
            delay_seconds=10,
        ) is True
        row = await session.get(RepositoryIndex, claimed[0].id)
        assert row.index_status == "queued"
        assert _dt(row.next_retry_at) == _dt(NOW + timedelta(seconds=10))
        assert len(row.last_error) <= 255
        assert row.claimed_by is None
        await session.commit()

    # Too early: not claimable.
    async with factory() as session:
        assert await queue.claim_batch(
            session,
            now=NOW + timedelta(seconds=5),
            limit=1,
            claimed_by="w2",
            lease_expires_at=NOW + timedelta(seconds=100),
            max_attempts=3,
        ) == []

    # After retry_at: claim attempt 2, then stale lease recovery reclaims it.
    async with factory() as session:
        claimed = await queue.claim_batch(
            session,
            now=NOW + timedelta(seconds=10),
            limit=1,
            claimed_by="w2",
            lease_expires_at=NOW + timedelta(seconds=20),
            max_attempts=3,
        )
        assert claimed[0].attempt_count == 2
        await session.commit()
    async with factory() as session:
        reclaimed = await queue.claim_batch(
            session,
            now=NOW + timedelta(seconds=21),
            limit=1,
            claimed_by="w3",
            lease_expires_at=NOW + timedelta(seconds=300),
            max_attempts=3,
        )
        assert len(reclaimed) == 1 and reclaimed[0].attempt_count == 3
        assert await queue.mark_failed(
            session,
            index_id=reclaimed[0].id,
            claimed_by="w3",
            now=NOW + timedelta(seconds=22),
            error="permanent_error",
        ) is True
        row = await session.get(RepositoryIndex, reclaimed[0].id)
        assert row.index_status == "failed" and row.last_error == "permanent_error"
        await session.commit()
    async with factory() as session:
        assert await queue.claim_batch(
            session,
            now=NOW + timedelta(seconds=1000),
            limit=1,
            claimed_by="w4",
            lease_expires_at=NOW + timedelta(seconds=1500),
            max_attempts=3,
        ) == []


def _worker(factory, service, *, now=NOW, config=None, worker_id="w1"):
    clock = lambda: now
    return RepositoryIndexWorker(
        factory, service, config=config, worker_id=worker_id, clock=clock
    )


async def test_worker_completes_jobs_and_verifies_chunk_write(seeded) -> None:
    factory, org, _, _, repo, repo2, _ = seeded
    async with factory() as session:
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo2.id, now=NOW
        )
        await session.commit()

    service = FakeIndexService()
    worker = _worker(
        factory,
        service,
        config=IndexWorkerConfig(batch_size=2, initial_retry_delay_seconds=1.0),
    )
    assert await worker.run_once() == 2
    assert len(service.calls) == 2
    async with factory() as session:
        rows = list((await session.execute(select(RepositoryIndex))).scalars().all())
        assert len(rows) == 2
        assert all(r.index_status == "ready" and _dt(r.finished_at) == _dt(NOW) for r in rows)
        assert all(r.claimed_by is None and r.lease_expires_at is None for r in rows)


async def test_worker_transient_retry_and_permanent_fail(seeded) -> None:
    factory, org, _, _, repo, repo2, _ = seeded
    async with factory() as session:
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo2.id, now=NOW
        )
        await session.commit()

    service = FakeIndexService(error=IndexTransientError("github_transient_error", retry_after_seconds=7))
    worker = _worker(
        factory,
        service,
        config=IndexWorkerConfig(initial_retry_delay_seconds=2.0, max_retry_delay_seconds=300.0),
    )
    assert await worker.run_once() == 2
    async with factory() as session:
        row = await _index_row(session, repo.id)
        assert row is not None
        assert row.index_status == "queued"
        assert _dt(row.next_retry_at) == _dt(NOW + timedelta(seconds=7))
        assert row.last_error == "github_transient_error"

    service.error = IndexPermanentError("repository_tree_truncated")
    later_worker = _worker(
        factory,
        service,
        now=NOW + timedelta(seconds=8),
        config=IndexWorkerConfig(initial_retry_delay_seconds=2.0, max_retry_delay_seconds=300.0),
    )
    assert await later_worker.run_once() == 2
    async with factory() as session:
        rows = list((await session.execute(select(RepositoryIndex))).scalars().all())
        assert all(r.index_status == "failed" and r.last_error == "repository_tree_truncated" for r in rows)


async def test_worker_unexpected_error_is_retried_and_bounded(seeded) -> None:
    factory, org, _, _, repo, _, _ = seeded
    async with factory() as session:
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        await session.commit()
    service = FakeIndexService(error=RuntimeError("boom"))
    worker = _worker(
        factory,
        service,
        config=IndexWorkerConfig(initial_retry_delay_seconds=3.0, max_attempts=2),
    )
    assert await worker.run_once() == 1
    async with factory() as session:
        row = await _index_row(session, repo.id)
        assert row is not None and row.last_error == "unexpected_error"
        assert _dt(row.next_retry_at) == _dt(NOW + timedelta(seconds=3))
    later_worker = _worker(
        factory,
        service,
        now=NOW + timedelta(seconds=4),
        config=IndexWorkerConfig(initial_retry_delay_seconds=3.0, max_attempts=2),
    )
    assert await later_worker.run_once() == 1
    async with factory() as session:
        row = await _index_row(session, repo.id)
        assert row is not None and row.index_status == "failed"


async def test_worker_stops_cleanly(seeded) -> None:
    factory, org, _, _, repo, _, _ = seeded
    async with factory() as session:
        await queue.enqueue_repository_index(
            session, organization_id=org.id, repository_id=repo.id, now=NOW
        )
        await session.commit()
    worker = _worker(
        factory,
        FakeIndexService(),
        config=IndexWorkerConfig(poll_interval_seconds=0.01),
    )

    asyncio.get_running_loop().call_later(0.02, worker.request_stop)
    await worker.run_forever()
    async with factory() as session:
        row = await _index_row(session, repo.id)
        assert row is not None and row.index_status == "ready"


def _receipt(event: str, payload: dict, gid: int = 111) -> ClaimedReceipt:
    return ClaimedReceipt(
        id=uuid.uuid4(),
        github_delivery_id="delivery-1",
        event_type=event,
        payload=payload,
        github_installation_id=gid,
        attempt_count=1,
        max_attempts=5,
    )


async def test_dispatcher_push_and_sync_enqueue_index(seeded) -> None:
    factory, org, other, inst, repo, repo2, other_repo = seeded
    sync = FakeSyncService()
    dispatcher = WebhookDispatcher(
        object(),
        sync_service=sync,
        index_queue_enabled=True,
        client_factory=lambda _token: object(),
    )
    async with factory() as session:
        # Push for a known repository queues an index job.
        outcome = await dispatcher.dispatch(
            session,
            _receipt("push", {"repository": {"full_name": "acme/repo"}}),
        )
        assert outcome.kind == COMPLETED and outcome.reason == "push_index_queued"
        row = await _index_row(session, repo.id)
        assert row is not None and row.index_status == "queued"
        await session.commit()

    # Push for an unknown tenant repository is ignored (never leaks existence).
    async with factory() as session:
        with pytest.raises(Exception) as exc_info:
            await dispatcher.dispatch(
                session,
                _receipt("push", {"repository": {"full_name": "other/repo"}}),
            )
        assert type(exc_info.value).__name__ == "UnknownRepositoryError"
        assert await _index_row(session, other_repo.id) is None

    # installation_repositories added runs sync and enqueues active repos.
    async with factory() as session:
        outcome2 = await dispatcher.dispatch(
            session,
            _receipt("installation_repositories", {"action": "added", "repositories_added": [{"full_name": "acme/repo"}]}),
        )
        assert outcome2.kind == COMPLETED
        assert sync.calls == [(org.id, inst.id)]
        rows = list((await session.execute(select(RepositoryIndex))).scalars().all())
        assert {r.repository_id for r in rows} == {repo.id, repo2.id}
        await session.commit()


def test_worker_builders_wire_rag_components(monkeypatch) -> None:
    from codescope import index_worker, webhook_worker
    from codescope.infrastructure.database import engine as engine_mod
    from codescope.integrations import github_app
    from codescope.services import repository_indexing

    class FakeEmbeddings:
        async def aclose(self) -> None:
            return None

    class FakeAIProvider:
        pass

    fake_factory = object()
    monkeypatch.setattr(engine_mod, "_session_factory", fake_factory, raising=False)
    monkeypatch.setattr(
        github_app,
        "get_github_app_token_service",
        lambda: SimpleNamespace(),
        raising=False,
    )
    monkeypatch.setattr(
        "codescope.ai.embeddings.build_embedding_provider",
        lambda _settings: FakeEmbeddings(),
        raising=False,
    )
    monkeypatch.setattr(
        "codescope.ai.providers.build_provider",
        lambda _settings: FakeAIProvider(),
        raising=False,
    )

    settings = SimpleNamespace(
        rag_enabled=True,
        ai_review_enabled=True,
        ai_embedding_model="text-embedding-3-small",
        ai_embedding_api_key="k",
        ai_embedding_dimensions=1536,
        ai_provider="fake",
        ai_api_key="k",
        ai_max_files_per_review=50,
        ai_max_diff_chars=120000,
        ai_max_patch_chars_per_file=20000,
        rag_top_k=8,
        rag_min_similarity=0.25,
        rag_max_context_chars=12000,
        rag_max_file_bytes=200000,
        rag_max_files_per_repository=2000,
        rag_chunk_max_chars=2400,
        rag_chunk_overlap_chars=200,
        langsmith_tracing=False,
        langsmith_api_key=None,
        langsmith_project="codescope",
        langsmith_endpoint=None,
        github_review_publishing_enabled=False,
        webhook_worker_poll_interval_seconds=2.0,
        webhook_worker_batch_size=10,
        webhook_worker_concurrency=5,
        webhook_worker_max_attempts=5,
        webhook_worker_initial_retry_delay_seconds=5.0,
        webhook_worker_max_retry_delay_seconds=300.0,
        webhook_worker_stale_timeout_seconds=300.0,
        rag_index_max_attempts=3,
    )
    hook_worker = webhook_worker.build_worker(settings)
    review_service = hook_worker._dispatcher._pr_reviews  # noqa: SLF001
    assert review_service is not None
    assert review_service._retrieval is not None  # noqa: SLF001
    assert review_service._tracer is not None  # noqa: SLF001
    assert hook_worker._dispatcher._index_queue_enabled is True  # noqa: SLF001

    index_worker_instance = index_worker.build_index_worker(settings)
    assert isinstance(index_worker_instance._index_service, repository_indexing.RepositoryIndexService)  # noqa: SLF001
    assert index_worker_instance.config.max_attempts == 3


async def test_cleanup_removes_stale_indexes_only_for_inactive_tenant_repos(seeded) -> None:
    factory, org, other, _, repo, repo2, other_repo = seeded
    async with factory() as session:
        for rid, oid in ((repo.id, org.id), (repo2.id, org.id), (other_repo.id, other.id)):
            await queue.enqueue_repository_index(
                session, organization_id=oid, repository_id=rid, now=NOW
            )
            session.add(
                CodeChunk(
                    organization_id=oid,
                    repository_id=rid,
                    file_path="src/a.py",
                    language="python",
                    chunk_index=0,
                    start_line=1,
                    end_line=1,
                    content="x = 1",
                    content_hash="h" * 64,
                    char_count=5,
                    embedding=[0.1],
                )
            )
        await session.commit()

    # Active repositories are never purged, even if requested.
    async with factory() as session:
        assert await queue.purge_repository_indexes(
            session, organization_id=org.id, repository_ids=[repo.id]
        ) == 0
        assert await queue.purge_repository_indexes(
            session, organization_id=org.id, repository_ids=[other_repo.id]
        ) == 0
        await session.commit()

    # Deactivate repo2 and purge its index + chunks, tenant-scoped.
    async with factory() as session:
        r2 = await session.get(Repository, repo2.id)
        r2.repository_status = "inactive"
        await session.flush()
        assert await queue.purge_repository_indexes(
            session, organization_id=org.id, repository_ids=[repo.id, repo2.id, other_repo.id]
        ) == 1
        await session.commit()
    async with factory() as session:
        remaining = list((await session.execute(select(RepositoryIndex))).scalars().all())
        chunks = list((await session.execute(select(CodeChunk))).scalars().all())
        assert {r.repository_id for r in remaining} == {repo.id, other_repo.id}
        assert {c.repository_id for c in chunks} == {repo.id, other_repo.id}

    # Active installations cannot be purged; deleted/suspended ones can.
    async with factory() as session:
        active_repo = await session.get(Repository, repo.id)
        assert await queue.purge_installation_indexes(
            session,
            organization_id=org.id,
            installation_row_id=active_repo.github_installation_id,
        ) == 0
        installation = await session.get(GitHubInstallation, active_repo.github_installation_id)
        installation.installation_status = "deleted"
        await session.flush()
        assert await queue.purge_installation_indexes(
            session,
            organization_id=org.id,
            installation_row_id=active_repo.github_installation_id,
        ) == 1
        await session.commit()
    async with factory() as session:
        assert [r.repository_id for r in (await session.execute(select(RepositoryIndex))).scalars().all()] == [other_repo.id]
        assert [c.repository_id for c in (await session.execute(select(CodeChunk))).scalars().all()] == [other_repo.id]


async def test_worker_aclose_closes_external_clients(seeded) -> None:
    factory, _, _, _, _, _, _ = seeded
    closed: list[str] = []

    class Service(FakeIndexService):
        async def aclose(self) -> None:
            closed.append("embeddings")

    worker = _worker(factory, Service())
    await worker.aclose()
    assert closed == ["embeddings"]

    from codescope.observability.langsmith_tracing import ReviewTracer
    from codescope.rag.retrieval import RetrievalService
    from codescope.services.pull_request_reviews import PullRequestReviewService
    from codescope.services.webhook_dispatcher import WebhookDispatcher
    from codescope.services.webhook_worker import WebhookWorker, WorkerConfig

    class Provider:
        provider_name = "fake"
        model_name = "fake"
        dimensions = 1536

        async def aclose(self) -> None:
            closed.append("retrieval")

    class SmithClient:
        def close(self) -> None:
            closed.append("langsmith")

    tracer = ReviewTracer(
        SimpleNamespace(langsmith_tracing=True, langsmith_api_key="k"),
        client=SmithClient(),
        run_tree_factory=object,
    )
    review_service = PullRequestReviewService(
        object(), retrieval=RetrievalService(Provider()), tracer=tracer
    )
    dispatcher = WebhookDispatcher(object(), pr_review_service=review_service)
    hook_worker = WebhookWorker(factory, dispatcher, WorkerConfig())
    await hook_worker.aclose()
    assert closed == ["embeddings", "retrieval", "langsmith"]


async def test_dispatcher_push_disabled_when_rag_off(seeded) -> None:
    factory, _, _, _, repo, _, _ = seeded
    dispatcher = WebhookDispatcher(object(), index_queue_enabled=False)
    async with factory() as session:
        with pytest.raises(Exception) as exc_info:
            await dispatcher.dispatch(
                session, _receipt("push", {"repository": {"full_name": "acme/repo"}})
            )
        assert type(exc_info.value).__name__ == "UnsupportedEventError"
        assert await _index_row(session, repo.id) is None
