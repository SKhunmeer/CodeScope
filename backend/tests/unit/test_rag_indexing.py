"""Unit tests for repository indexing and incremental updates (Task 11)."""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from codescope.ai.providers import (
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
)
from codescope.infrastructure.database.models import (
    Base,
    CodeChunk,
    GitHubInstallation,
    Organization,
    Repository,
    RepositoryIndex,
)
from codescope.integrations.github.api_client import (
    GitHubBranchHead,
    GitHubTreeEntry,
    GitHubTreeResult,
)
from codescope.observability import metrics as metrics_mod
from codescope.services.repository_indexing import (
    IndexPermanentError,
    IndexTransientError,
    RepositoryIndexService,
)


DIMS = 1536


class FakeEmbeddings:
    provider_name = "fake"
    model_name = "fake-embed"
    dimensions = DIMS

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[list[str]] = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.error is not None:
            raise self.error
        return [[0.01 * (i % 10 + 1)] * DIMS for i in range(len(texts))]

    async def aclose(self) -> None:
        return None


class FakeGitHubClient:
    def __init__(
        self,
        files: dict[str, str],
        *,
        truncated: bool = False,
        commit_sha: str = "c" * 40,
        blob_error: Exception | None = None,
    ) -> None:
        self.files = files
        self.truncated = truncated
        self.commit_sha = commit_sha
        self.blob_error = blob_error
        self.blob_fetches: list[str] = []
        self.closed = False

    async def get_branch_head(self, full_name: str, branch: str) -> GitHubBranchHead:
        assert branch == "main"
        return GitHubBranchHead(commit_sha=self.commit_sha, tree_sha="t" * 40)

    async def get_repository_tree(self, full_name: str, tree_sha: str) -> GitHubTreeResult:
        entries = [
            GitHubTreeEntry(
                path=path,
                entry_type="blob",
                sha=_sha(path, text),
                size=len(text.encode("utf-8")),
            )
            for path, text in sorted(self.files.items())
        ]
        return GitHubTreeResult(tree_sha=tree_sha, entries=entries, truncated=self.truncated)

    async def get_blob_text(self, full_name: str, blob_sha: str) -> str | None:
        self.blob_fetches.append(blob_sha)
        if self.blob_error is not None:
            raise self.blob_error
        for path, text in self.files.items():
            if _sha(path, text) == blob_sha:
                return text
        return None

    async def aclose(self) -> None:
        self.closed = True


def _sha(path: str, text: str) -> str:
    import hashlib

    return hashlib.sha256(f"{path}:{text}".encode()).hexdigest()


class FakeTokenService:
    def __init__(self) -> None:
        self._settings = SimpleNamespace(
            github_api_base_url="https://api.github.com",
            github_api_version="2022-11-28",
        )

    async def get_installation_access_token(self, gid: int) -> SimpleNamespace:
        return SimpleNamespace(token="installation-token")


@pytest_asyncio.fixture
async def seeded():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        org = Organization(name="Acme", slug="acme", status="active")
        other_org = Organization(name="Other", slug="other", status="active")
        session.add_all([org, other_org])
        await session.flush()
        inst = GitHubInstallation(
            organization_id=org.id,
            github_installation_id=12345,
            account_login="acme",
            account_type="Organization",
            installation_status="active",
        )
        other_inst = GitHubInstallation(
            organization_id=other_org.id,
            github_installation_id=54321,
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
        other_repo = Repository(
            organization_id=other_org.id,
            github_installation_id=other_inst.id,
            github_repository_id=2,
            name="repo",
            full_name="other/repo",
            default_branch="main",
            is_private=False,
            repository_status="active",
        )
        session.add_all([repo, other_repo])
        await session.flush()
        yield session, org, other_org, repo, other_repo
    await engine.dispose()


def _service(github: FakeGitHubClient, embeddings: FakeEmbeddings) -> RepositoryIndexService:
    return RepositoryIndexService(
        FakeTokenService(),
        embeddings,
        client_factory=lambda _token: github,
    )


async def _chunks(session: AsyncSession, org_id: uuid.UUID, repo_id: uuid.UUID) -> list[CodeChunk]:
    return list(
        (
            await session.execute(
                select(CodeChunk).where(
                    CodeChunk.organization_id == org_id,
                    CodeChunk.repository_id == repo_id,
                )
            )
        ).scalars().all()
    )


def _metric(name: str, labels: dict[str, str] | None = None) -> float:
    assert metrics_mod.init_metrics() is metrics_mod.REGISTRY
    return metrics_mod.REGISTRY.get_sample_value(name, labels) or 0.0


async def test_full_index_and_incremental_noop(seeded) -> None:
    session, org, other_org, repo, other_repo = seeded
    ok_runs_before = _metric("codescope_rag_index_runs_total", {"outcome": "ok"})
    files_before = _metric("codescope_rag_index_files_processed_total")
    chunks_before = _metric("codescope_rag_index_chunks_processed_total")
    files = {
        "src/app.py": "def main():\n    return 42\n",
        "README.md": "not source",
        "uv.lock": "lock",
        "node_modules/a.js": "vendor",
        "assets/logo.png": "binary",
    }
    github = FakeGitHubClient(files)
    embeddings = FakeEmbeddings()
    service = _service(github, embeddings)

    report = await service.index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    assert report.files_seen == 1
    assert report.files_indexed == 1
    assert report.chunks_written >= 1
    assert _metric("codescope_rag_index_runs_total", {"outcome": "ok"}) == ok_runs_before + 1
    assert (
        _metric("codescope_rag_index_files_processed_total")
        == files_before + report.files_indexed
    )
    assert (
        _metric("codescope_rag_index_chunks_processed_total")
        == chunks_before + report.chunks_written
    )
    assert report.commit_sha == "c" * 40
    assert github.closed
    chunks = await _chunks(session, org.id, repo.id)
    assert chunks
    assert all(c.organization_id == org.id and c.repository_id == repo.id for c in chunks)
    assert all(len(c.embedding) == DIMS for c in chunks)
    assert chunks[0].blob_sha == _sha("src/app.py", files["src/app.py"])
    assert await _chunks(session, other_org.id, other_repo.id) == []

    index_row = (
        await session.execute(
            select(RepositoryIndex).where(RepositoryIndex.repository_id == repo.id)
        )
    ).scalar_one()
    assert index_row.index_status == "ready"
    assert index_row.chunk_count == len(chunks)
    assert index_row.file_count == 1
    assert index_row.embedding_model == "fake-embed"
    assert index_row.embedding_dimensions == DIMS

    # Second run with unchanged tree: no blob fetch and no embedding call.
    github2 = FakeGitHubClient(files)
    embeddings2 = FakeEmbeddings()
    report2 = await _service(github2, embeddings2).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    assert report2.files_unchanged == 1
    assert report2.chunks_written == 0
    assert report2.chunks_deleted == 0
    assert github2.blob_fetches == []
    assert embeddings2.calls == []


async def test_changed_and_removed_files_replace_chunks(seeded) -> None:
    session, org, _, repo, _ = seeded
    initial = {"src/a.py": "a = 1\n", "src/b.py": "b = 2\n"}
    await _service(FakeGitHubClient(initial), FakeEmbeddings()).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    before = await _chunks(session, org.id, repo.id)
    assert {c.file_path for c in before} == {"src/a.py", "src/b.py"}

    # a.py modified, b.py deleted, c.py added.
    updated = {"src/a.py": "a = 999\n", "src/c.py": "c = 3\n"}
    github = FakeGitHubClient(updated)
    report = await _service(github, FakeEmbeddings()).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    assert report.files_indexed == 2
    assert report.files_removed == 1
    assert len(github.blob_fetches) == 2
    after = await _chunks(session, org.id, repo.id)
    assert {c.file_path for c in after} == {"src/a.py", "src/c.py"}
    assert all(c.commit_sha == github.commit_sha for c in after)


async def test_truncated_tree_is_permanent_and_keeps_old_index(seeded) -> None:
    session, org, _, repo, _ = seeded
    await _service(FakeGitHubClient({"src/a.py": "a = 1\n"}), FakeEmbeddings()).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    before = await _chunks(session, org.id, repo.id)
    error_runs_before = _metric("codescope_rag_index_runs_total", {"outcome": "error"})
    with pytest.raises(IndexPermanentError, match="repository_tree_truncated"):
        await _service(
            FakeGitHubClient({"src/a.py": "a = 2\n"}, truncated=True), FakeEmbeddings()
        ).index_repository(session, organization_id=org.id, repository_id=repo.id)
    assert _metric("codescope_rag_index_runs_total", {"outcome": "error"}) == error_runs_before + 1
    assert len(await _chunks(session, org.id, repo.id)) == len(before)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AIProviderRateLimitError("rate", retry_after_seconds=7), IndexTransientError),
        (AIProviderTransientError("down"), IndexTransientError),
        (AIProviderPermanentError("bad"), IndexPermanentError),
    ],
)
async def test_embedding_failure_maps_to_index_error(seeded, error, expected) -> None:
    session, org, _, repo, _ = seeded
    with pytest.raises(expected):
        await _service(
            FakeGitHubClient({"src/a.py": "a = 1\n"}), FakeEmbeddings(error=error)
        ).index_repository(session, organization_id=org.id, repository_id=repo.id)
    assert await _chunks(session, org.id, repo.id) == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AIProviderRateLimitError("rate", retry_after_seconds=9), IndexTransientError),
        (AIProviderTransientError("down"), IndexTransientError),
    ],
)
async def test_github_blob_failure_maps_to_transient(seeded, error, expected) -> None:
    session, org, _, repo, _ = seeded
    with pytest.raises(expected):
        await _service(
            FakeGitHubClient({"src/a.py": "a = 1\n"}, blob_error=error), FakeEmbeddings()
        ).index_repository(session, organization_id=org.id, repository_id=repo.id)


async def test_tenant_mismatch_and_inactive_repository(seeded) -> None:
    session, _, other_org, repo, other_repo = seeded
    service = _service(FakeGitHubClient({"src/a.py": "a = 1\n"}), FakeEmbeddings())
    with pytest.raises(IndexPermanentError, match="repository_not_found"):
        await service.index_repository(
            session, organization_id=other_org.id, repository_id=repo.id
        )
    other_repo.repository_status = "disabled"
    await session.flush()
    with pytest.raises(IndexPermanentError, match="repository_inactive"):
        await service.index_repository(
            session, organization_id=other_org.id, repository_id=other_repo.id
        )


async def test_binary_blob_is_skipped_and_stale_chunks_removed(seeded) -> None:
    session, org, _, repo, _ = seeded
    await _service(FakeGitHubClient({"src/a.py": "a = 1\n"}), FakeEmbeddings()).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )

    class BinaryClient(FakeGitHubClient):
        async def get_blob_text(self, full_name: str, blob_sha: str) -> str | None:
            return None

    report = await _service(BinaryClient({"src/a.py": "a = 2\n"}), FakeEmbeddings()).index_repository(
        session, organization_id=org.id, repository_id=repo.id
    )
    assert report.files_skipped == 1
    assert await _chunks(session, org.id, repo.id) == []
    assert int(
        (
            await session.execute(
                select(func.count()).select_from(CodeChunk).where(CodeChunk.repository_id == repo.id)
            )
        ).scalar_one()
    ) == 0


async def test_github_tree_and_blob_client_helpers() -> None:
    import httpx

    from codescope.integrations.github.api_client import GitHubInstallationClient

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/branches/release/1.0"):
            return httpx.Response(
                200,
                json={"commit": {"sha": "head-sha", "commit": {"tree": {"sha": "tree-sha"}}}},
            )
        if request.url.path.endswith("/git/trees/tree-sha"):
            return httpx.Response(
                200,
                json={
                    "sha": "tree-sha",
                    "truncated": True,
                    "tree": [{"path": "src/a.py", "type": "blob", "sha": "blob-sha", "size": 9}],
                },
            )
        if request.url.path.endswith("/git/blobs/blob-sha"):
            return httpx.Response(
                200,
                json={
                    "encoding": "base64",
                    "content": base64.b64encode(b"a = 1\n\x00").decode(),
                },
            )
        raise AssertionError(f"unexpected path {request.url.path}")

    client = GitHubInstallationClient(
        installation_token="tok",
        api_base_url="https://api.github.com",
        api_version="2022-11-28",
        transport=httpx.MockTransport(handler),
    )
    try:
        head = await client.get_branch_head("acme/repo", "release/1.0")
        assert head.commit_sha == "head-sha" and head.tree_sha == "tree-sha"
        tree = await client.get_repository_tree("acme/repo", head.tree_sha)
        assert tree.truncated is True
        assert tree.entries[0].path == "src/a.py"
        assert tree.entries[0].size == 9
        assert await client.get_blob_text("acme/repo", "blob-sha") is None
        assert datetime.now(UTC).tzinfo is not None
    finally:
        await client.aclose()
