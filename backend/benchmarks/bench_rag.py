"""Benchmark pgvector RAG retrieval latency and evaluate Recall@5/Precision@5/MRR@5.

Runs real ``RetrievalService`` queries against real PostgreSQL + pgvector using
the fixed JSON dataset in ``benchmarks/data/rag_eval_dataset.json``. A
deterministic offline hashed-lexical embedder replaces the paid embedding API
so repeated runs are reproducible without credentials.

Usage (from backend/):
    python -m benchmarks.bench_rag --database-url ... --repeats 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from benchmarks.common import (
    DeterministicEmbedder,
    configure_benchmark_logging,
    elapsed_ms,
    environment_metadata,
    evaluation_metrics,
    latency_stats,
    make_engine,
    probe_services,
    reset_schema,
    seed_tenant,
    write_json,
)
from benchmarks.dataset import load_dataset
from codescope.infrastructure.database.models import CodeChunk
from codescope.rag.retrieval import RetrievalService

SCHEMA = "benchmark"


async def _seed_corpus(
    session_factory,
    *,
    org_id: uuid.UUID,
    repo_id: uuid.UUID,
    corpus,
    embedder: DeterministicEmbedder,
) -> dict[str, str]:
    """Insert dataset chunks with deterministic embeddings; return corpus_id -> chunk_id."""
    from sqlalchemy import select

    vectors = await embedder.embed_texts([item.content for item in corpus])
    mapping: dict[str, str] = {}
    async with session_factory() as session:
        async with session.begin():
            for item, vector in zip(corpus, vectors, strict=True):
                row = CodeChunk(
                    organization_id=org_id,
                    repository_id=repo_id,
                    file_path=item.path,
                    language=item.language,
                    chunk_index=0,
                    start_line=1,
                    end_line=max(1, len(item.content.splitlines())),
                    symbol=None,
                    content=item.content,
                    content_hash=uuid.uuid5(uuid.NAMESPACE_URL, item.id).hex,
                    char_count=len(item.content),
                    blob_sha="b" * 40,
                    commit_sha="c" * 40,
                    embedding=vector,
                )
                session.add(row)
                await session.flush()
                mapping[item.id] = str(row.id)
            stored = (await session.execute(select(CodeChunk).where(CodeChunk.organization_id == org_id))).all()
            if len(stored) != len(corpus):
                raise RuntimeError("corpus seeding count mismatch")
    return mapping


async def run_rag_benchmark(
    *,
    database_url: str,
    redis_url: str = "",
    repeats: int = 5,
    warmup: int = 2,
    schema: str = SCHEMA,
) -> dict[str, Any]:
    dataset = load_dataset()
    engine = make_engine(database_url, schema=schema)
    try:
        await reset_schema(engine, schema)
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        org_id, _, repo_id, _, _ = await seed_tenant(factory, slug_suffix=schema)
        embedder = DeterministicEmbedder()
        chunk_to_corpus = await _seed_corpus(
            factory, org_id=org_id, repo_id=repo_id, corpus=dataset.corpus, embedder=embedder
        )
        chunk_to_corpus = {chunk_id: corpus_id for corpus_id, chunk_id in chunk_to_corpus.items()}

        eval_service = RetrievalService(embedder, top_k=5, min_similarity=0.0, max_context_chars=100000)
        default_service = RetrievalService(embedder)

        async with factory() as session:
            for query in dataset.queries[:warmup]:
                await eval_service.retrieve(
                    session,
                    organization_id=org_id,
                    repository_id=repo_id,
                    query=query.query,
                    top_k=5,
                    min_similarity=0.0,
                    max_context_chars=100000,
                )

            rankings: list[list[str]] = []
            eval_latencies_ms: list[float] = []
            default_latencies_ms: list[float] = []
            per_query: list[dict[str, Any]] = []

            for query in dataset.queries:
                query_latencies: list[float] = []
                ranking: list[str] = []
                for repeat in range(repeats):
                    started = time.perf_counter()
                    results = await eval_service.retrieve(
                        session,
                        organization_id=org_id,
                        repository_id=repo_id,
                        query=query.query,
                        top_k=5,
                        min_similarity=0.0,
                        max_context_chars=100000,
                    )
                    elapsed = elapsed_ms(started)
                    eval_latencies_ms.append(elapsed)
                    query_latencies.append(elapsed)
                    if repeat == 0:
                        ranking = [chunk_to_corpus[str(item.chunk_id)] for item in results]
                    started = time.perf_counter()
                    await default_service.retrieve(
                        session,
                        organization_id=org_id,
                        repository_id=repo_id,
                        query=query.query,
                    )
                    default_latencies_ms.append(elapsed_ms(started))
                rankings.append(ranking)
                hits = sum(1 for item in ranking if item in query.relevant_ids)
                first = next((i + 1 for i, item in enumerate(ranking) if item in query.relevant_ids), None)
                per_query.append(
                    {
                        "query_id": query.id,
                        "relevant_count": len(query.relevant_ids),
                        "returned_count": len(ranking),
                        "hits_at_5": hits,
                        "first_relevant_rank": first,
                        "latency_ms": latency_stats(query_latencies),
                    }
                )
    finally:
        await engine.dispose()

    scores = evaluation_metrics(
        rankings, [query.relevant_ids for query in dataset.queries], k=5
    )
    postgres_version, redis_version = await probe_services(database_url, redis_url)
    return {
        "benchmark": "rag_retrieval_and_evaluation",
        "environment": environment_metadata(
            database_url=database_url,
            redis_url=redis_url,
            concurrency=1,
            methodology=(
                "Real RetrievalService + pgvector cosine query on PostgreSQL, seeded with "
                "the fixed synthetic JSON dataset. Queries evaluated with top_k=5, "
                "min_similarity=0.0, and a large char budget to isolate ranking quality. "
                "Latency measured with time.perf_counter around retrieve(), nearest-rank "
                "percentiles; warmup excluded. Recall@5/Precision@5/MRR@5 are macro-averaged "
                "over all queries. Embeddings come from the offline deterministic hashed-lexical "
                "test double, so relevance scores reflect lexical retrieval mechanics, NOT "
                "production semantic embedding quality."
            ),
            postgres_version=postgres_version,
            redis_version=redis_version,
        ),
        "dataset": {
            "name": dataset.name,
            "description": dataset.description,
            "corpus_chunks": dataset.corpus_size,
            "queries": dataset.query_count,
            "graded_relevance_pairs": dataset.graded_relevance_count,
            "embedding_dimensions": embedder.dimensions,
            "embedding_model": embedder.model_name,
        },
        "parameters": {
            "top_k": 5,
            "min_similarity": 0.0,
            "repeats_per_query": repeats,
            "warmup_queries": warmup,
            "total_eval_queries": len(dataset.queries) * repeats,
        },
        "scores": scores,
        "retrieval_latency_ms": latency_stats(eval_latencies_ms),
        "default_config_retrieval_latency_ms": latency_stats(default_latencies_ms),
        "per_query": per_query,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--redis-url", default="")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configure_benchmark_logging()
    result = asyncio.run(
        run_rag_benchmark(
            database_url=args.database_url, redis_url=args.redis_url, repeats=args.repeats
        )
    )
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
