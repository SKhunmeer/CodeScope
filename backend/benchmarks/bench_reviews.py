"""Benchmark end-to-end pull request review processing time.

Runs the real ``PullRequestReviewService`` (prompt building, real pgvector RAG
retrieval, structured-output validation, review + finding insertion and commit)
for distinct seeded PRs. GitHub, embedding, and LLM APIs are replaced by
deterministic offline doubles and labelled as such in the report.

Usage (from backend/):
    python -m benchmarks.bench_reviews --database-url ... --prs 12 --files 6
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmarks.common import (
    DeterministicEmbedder,
    configure_benchmark_logging,
    DeterministicReviewProvider,
    elapsed_ms,
    environment_metadata,
    latency_stats,
    make_engine,
    probe_services,
    reset_schema,
    seed_tenant,
    write_json,
)
from codescope.infrastructure.database.models import (
    CodeChunk,
    PullRequest,
    PullRequestFile,
    PullRequestReview,
    ReviewFinding,
)
from codescope.rag.retrieval import RetrievalService
from codescope.services.pull_request_reviews import PullRequestReviewService

SCHEMA = "benchmark"


class _TimedEmbedder(DeterministicEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.duration_ms: list[float] = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        started = time.perf_counter()
        result = await super().embed_texts(texts)
        self.duration_ms.append(elapsed_ms(started))
        return result


class _TimedProvider(DeterministicReviewProvider):
    def __init__(self) -> None:
        super().__init__()
        self.duration_ms: list[float] = []

    async def complete_review(self, *, system_prompt: str, user_prompt: str):
        started = time.perf_counter()
        result = await super().complete_review(system_prompt=system_prompt, user_prompt=user_prompt)
        self.duration_ms.append(elapsed_ms(started))
        return result


async def _seed_rag_corpus(
    session, *, organization_id: uuid.UUID, repository_id: uuid.UUID
) -> int:
    """Insert deterministic context chunks that match the benchmark PR files."""
    embedder = DeterministicEmbedder()
    texts = [
        "def check_rate_limit(client_ip_hash, policy): fixed window redis lua counter",
        "verify_signature hmac sha256 webhook secret constant time compare",
        "pgvector cosine_distance retrieval top_k embedding 1536 dimensions",
        "index queue claim lease skip locked exponential backoff retry",
        "validate_review_output structured findings severity confidence",
    ] * 4
    vectors = await embedder.embed_texts(texts)
    for index, (text, vector) in enumerate(zip(texts, vectors, strict=True)):
        session.add(
            CodeChunk(
                organization_id=organization_id,
                repository_id=repository_id,
                file_path=f"src/context/module_{index % 5}.py",
                language="python",
                chunk_index=index,
                start_line=1,
                end_line=2,
                symbol=None,
                content=text,
                content_hash=hashlib.sha256(f"chunk-{index}".encode()).hexdigest(),
                char_count=len(text),
                blob_sha="b" * 40,
                commit_sha="c" * 40,
                embedding=vector,
            )
        )
    return len(texts)


async def _seed_review_pr(
    session,
    *,
    organization_id: uuid.UUID,
    repository_id: uuid.UUID,
    index: int,
    file_count: int,
) -> PullRequest:
    head_sha = hashlib.sha256(f"bench-pr-{index}".encode()).hexdigest()
    pr = PullRequest(
        organization_id=organization_id,
        repository_id=repository_id,
        github_pr_id=f"BENCH_PR_{index}_{uuid.uuid4().hex[:8]}",
        github_pr_number=1000 + index,
        title=f"Benchmark review {index}: fixed window rate limit and webhook signature",
        body="Deterministic fixture for end-to-end review timing.",
        state="open",
        merged=False,
        draft=False,
        head_branch=f"bench/{index}",
        base_branch="main",
        head_sha=head_sha,
        base_sha="0" * 40,
        author_login="bench",
        author_github_id=1,
        html_url=None,
        payload=None,
        last_delivery_id=None,
        github_created_at=None,
        github_updated_at=None,
        github_closed_at=None,
        github_merged_at=None,
        files_sync_state="complete",
        files_stored_count=file_count,
        files_expected_total=file_count,
    )
    session.add(pr)
    await session.flush()
    for file_index in range(file_count):
        filename = f"src/module_{file_index % 5}/file_{file_index:02d}.py"
        patch = (
            "@@ -0,0 +1,4 @@\n"
            f"+def check_rate_limit_{file_index}(value):\n"
            "+    # fixed window redis signature pgvector\n"
            "+    return value\n"
            "+"
        )
        session.add(
            PullRequestFile(
                organization_id=organization_id,
                pull_request_id=pr.id,
                filename=filename,
                status="added",
                additions=4,
                deletions=0,
                changes=4,
                patch=patch,
                patch_missing=False,
                blob_sha=None,
                commit_sha=head_sha,
                synced_at=datetime.now(UTC),
            )
        )
    await session.flush()
    return pr


async def run_review_benchmark(
    *,
    database_url: str,
    redis_url: str = "",
    prs: int = 12,
    files_per_pr: int = 6,
    schema: str = SCHEMA,
) -> dict[str, Any]:
    if prs < 1 or files_per_pr < 1:
        raise ValueError("prs and files_per_pr must be >= 1")
    engine = make_engine(database_url, schema=schema)
    per_review: list[dict[str, Any]] = []
    embedder = _TimedEmbedder()
    provider = _TimedProvider()
    retrieval = RetrievalService(
        embedder, top_k=8, min_similarity=0.0, max_context_chars=12000
    )
    service = PullRequestReviewService(provider, retrieval=retrieval)
    try:
        await reset_schema(engine, schema)
        from sqlalchemy import func, select
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        org_id, _, repo_id, _, _ = await seed_tenant(factory, slug_suffix=schema)
        async with factory() as session:
            async with session.begin():
                corpus_chunks = await _seed_rag_corpus(
                    session, organization_id=org_id, repository_id=repo_id
                )

        for pr_index in range(prs):
            async with factory() as session:
                async with session.begin():
                    pr = await _seed_review_pr(
                        session,
                        organization_id=org_id,
                        repository_id=repo_id,
                        index=pr_index,
                        file_count=files_per_pr,
                    )
            async with factory() as session:
                started = time.perf_counter()
                outcome = await service.review_pull_request(
                    session, pull_request=pr, organization_id=org_id
                )
                review: PullRequestReview = outcome.review
                if review.review_status != "completed" or outcome.already_reviewed:
                    raise RuntimeError(f"benchmark review {pr_index} did not complete")
                await session.commit()
                wall_ms = elapsed_ms(started)
            per_review.append(
                {
                    "pr_index": pr_index,
                    "wall_ms": round(wall_ms, 3),
                    "files_reviewed": review.files_reviewed,
                    "rag_chunks": review.rag_chunk_count,
                    "findings": review.finding_count,
                }
            )
        async with factory() as session:
            review_count = int((await session.execute(select(func.count()).select_from(PullRequestReview))).scalar_one())
            finding_count = int((await session.execute(select(func.count()).select_from(ReviewFinding))).scalar_one())
        await service.aclose()
    finally:
        await engine.dispose()

    wall_values = [item["wall_ms"] for item in per_review]
    provider_values = provider.duration_ms
    postgres_version, redis_version = await probe_services(database_url, redis_url)
    return {
        "benchmark": "end_to_end_pr_review",
        "environment": environment_metadata(
            database_url=database_url,
            redis_url=redis_url,
            concurrency=1,
            methodology=(
                "Real PullRequestReviewService.review_pull_request with real PostgreSQL "
                "writes and real pgvector RAG retrieval over seeded chunks, including "
                "prompt construction, validation, review/finding inserts, and session "
                "commit. Each PR has a unique head SHA so the duplicate guard is not hit. "
                "Wall time is measured with time.perf_counter around the service call and "
                "commit. Provider and embedder durations are offline deterministic test "
                "doubles, NOT live LLM or embedding API latency."
            ),
            postgres_version=postgres_version,
            redis_version=redis_version,
        ),
        "dataset": {
            "prs": prs,
            "files_per_pr": files_per_pr,
            "rag_corpus_chunks": corpus_chunks,
            "model": provider.model_name,
            "embedding_model": embedder.model_name,
        },
        "parameters": {
            "rag_top_k": 8,
            "rag_min_similarity": 0.0,
            "rag_max_context_chars": 12000,
            "concurrency": 1,
        },
        "end_to_end_latency_ms": latency_stats(wall_values),
        "provider_phase_ms": latency_stats(provider_values),
        "embedding_phase_ms": latency_stats(embedder.duration_ms),
        "persisted_reviews": review_count,
        "persisted_findings": finding_count,
        "total_wall_seconds": round(sum(wall_values) / 1000.0, 3),
        "per_review": per_review,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--redis-url", default="")
    parser.add_argument("--prs", type=int, default=12)
    parser.add_argument("--files", type=int, default=6)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configure_benchmark_logging()
    result = asyncio.run(
        run_review_benchmark(
            database_url=args.database_url,
            redis_url=args.redis_url,
            prs=args.prs,
            files_per_pr=args.files,
        )
    )
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
