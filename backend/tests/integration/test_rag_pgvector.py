"""PostgreSQL + pgvector integration tests for RAG storage and retrieval (Task 11).

Requires TEST_DATABASE_URL pointing to a PostgreSQL database with the
pgvector extension installed (conftest skips otherwise).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from codescope.ai.providers import AIProviderRateLimitError, AIProviderTransientError
from codescope.infrastructure.database.models import (
    CodeChunk,
    GitHubInstallation,
    Organization,
    Repository,
)
from codescope.infrastructure.database.models.repository_index import EMBEDDING_DIMENSIONS
from codescope.rag.retrieval import RetrievalError, RetrievalService


class FakeEmbeddings:
    provider_name = "fake"
    model_name = "fake-embed"
    dimensions = EMBEDDING_DIMENSIONS

    def __init__(self, vector: list[float] | None = None, error: Exception | None = None) -> None:
        self.vector = vector or _unit_vector(0)
        self.error = error

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.error is not None:
            raise self.error
        return [list(self.vector) for _ in texts]

    async def aclose(self) -> None:
        return None


def _unit_vector(axis: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[axis] = 1.0
    return vector


async def _seed(db_session) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    org_a = Organization(name="Org A", slug=f"org-a-{uuid.uuid4().hex[:8]}", status="active")
    org_b = Organization(name="Org B", slug=f"org-b-{uuid.uuid4().hex[:8]}", status="active")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    inst_a = GitHubInstallation(
        organization_id=org_a.id,
        github_installation_id=80000 + uuid.uuid4().int % 100000,
        account_login="a",
        account_type="Organization",
        installation_status="active",
    )
    inst_b = GitHubInstallation(
        organization_id=org_b.id,
        github_installation_id=80000 + uuid.uuid4().int % 100000,
        account_login="b",
        account_type="Organization",
        installation_status="active",
    )
    db_session.add_all([inst_a, inst_b])
    await db_session.flush()
    repo_a = Repository(
        organization_id=org_a.id,
        github_installation_id=inst_a.id,
        github_repository_id=90000 + uuid.uuid4().int % 100000,
        name="repo-a",
        full_name="org-a/repo-a",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    repo_b = Repository(
        organization_id=org_b.id,
        github_installation_id=inst_b.id,
        github_repository_id=90000 + uuid.uuid4().int % 100000,
        name="repo-b",
        full_name="org-b/repo-b",
        default_branch="main",
        is_private=False,
        repository_status="active",
    )
    db_session.add_all([repo_a, repo_b])
    await db_session.flush()

    def chunk(org_id, repo_id, path, axis, idx=0, content=None):
        text = content or f"# {path}\nvalue = {axis}\n"
        return CodeChunk(
            organization_id=org_id,
            repository_id=repo_id,
            file_path=path,
            language="python",
            chunk_index=idx,
            start_line=1,
            end_line=2,
            symbol="value",
            content=text,
            content_hash=uuid.uuid4().hex,
            char_count=len(text),
            blob_sha="b" * 40,
            commit_sha="c" * 40,
            embedding=_unit_vector(axis),
        )

    db_session.add_all(
        [
            chunk(org_a.id, repo_a.id, "src/exact.py", 0),
            chunk(org_a.id, repo_a.id, "src/orthogonal.py", 1),
            chunk(org_b.id, repo_b.id, "src/other_tenant.py", 0),
        ]
    )
    await db_session.flush()
    return org_a.id, org_b.id, repo_a.id, repo_b.id


@pytest.mark.integration
async def test_pgvector_cosine_retrieval_enforces_tenant_and_repo_isolation(db_session) -> None:
    org_a, org_b, repo_a, repo_b = await _seed(db_session)
    service = RetrievalService(FakeEmbeddings(), top_k=8, min_similarity=0.5)

    results = await service.retrieve(
        db_session,
        organization_id=org_a,
        repository_id=repo_a,
        query="find the exact match",
    )
    assert len(results) == 1
    assert results[0].file_path == "src/exact.py"
    assert results[0].similarity >= 0.99
    assert results[0].source_dict()["file_path"] == "src/exact.py"
    assert "content" not in results[0].source_dict()

    # Lower threshold allows the orthogonal chunk too, still tenant-scoped.
    broad = await service.retrieve(
        db_session,
        organization_id=org_a,
        repository_id=repo_a,
        query="find anything",
        min_similarity=0.0,
    )
    assert {r.file_path for r in broad} == {"src/exact.py", "src/orthogonal.py"}

    # Another tenant querying the same vector cannot see org A's chunk.
    other = await service.retrieve(
        db_session,
        organization_id=org_b,
        repository_id=repo_b,
        query="find exact",
    )
    assert len(other) == 1
    assert other[0].file_path == "src/other_tenant.py"

    # Cross-tenant / cross-repo query returns nothing.
    assert await service.retrieve(
        db_session,
        organization_id=org_b,
        repository_id=repo_a,
        query="find exact",
    ) == []


@pytest.mark.integration
async def test_retrieval_respects_top_k_and_char_budget(db_session) -> None:
    org_a, _, repo_a, _ = await _seed(db_session)
    long_text = "x" * 900
    db_session.add(
        CodeChunk(
            organization_id=org_a,
            repository_id=repo_a,
            file_path="src/long.py",
            language="python",
            chunk_index=9,
            start_line=1,
            end_line=1,
            symbol=None,
            content=long_text,
            content_hash="h" * 64,
            char_count=len(long_text),
            embedding=_unit_vector(0),
        )
    )
    await db_session.flush()

    service = RetrievalService(FakeEmbeddings(), min_similarity=0.5)
    only_one = await service.retrieve(
        db_session, organization_id=org_a, repository_id=repo_a, query="q", top_k=1
    )
    assert len(only_one) == 1

    clipped = await service.retrieve(
        db_session,
        organization_id=org_a,
        repository_id=repo_a,
        query="q",
        top_k=8,
        max_context_chars=100,
    )
    assert len(clipped) == 1
    assert len(clipped[0].content) <= 100


@pytest.mark.integration
async def test_retrieval_error_handling(db_session) -> None:
    org_a, _, repo_a, _ = await _seed(db_session)
    for error, reason in (
        (AIProviderRateLimitError("rl", retry_after_seconds=3), "embedding_rate_limited"),
        (AIProviderTransientError("down"), "embedding_transient_error"),
    ):
        service = RetrievalService(FakeEmbeddings(error=error))
        with pytest.raises(RetrievalError) as exc_info:
            await service.retrieve(
                db_session, organization_id=org_a, repository_id=repo_a, query="q"
            )
        assert exc_info.value.reason == reason

    bad = RetrievalService(FakeEmbeddings(vector=[0.5] * 8))
    with pytest.raises(RetrievalError, match="embedding_invalid"):
        await bad.retrieve(db_session, organization_id=org_a, repository_id=repo_a, query="q")

    empty = await RetrievalService(FakeEmbeddings()).retrieve(
        db_session, organization_id=org_a, repository_id=repo_a, query="   "
    )
    assert empty == []
