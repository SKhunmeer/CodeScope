"""Benchmark repository indexing throughput against real PostgreSQL + pgvector.

Exercises the real ``RepositoryIndexService`` (chunking, embedding, deletes,
inserts, index-state upsert) with a deterministic in-memory GitHub tree/blob
double and the offline deterministic embedder.

Usage (from backend/):
    python -m benchmarks.bench_indexing --database-url ... --files 60 --runs 3
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from benchmarks.common import (
    DeterministicEmbedder,
    configure_benchmark_logging,
    elapsed_ms,
    environment_metadata,
    latency_stats,
    make_engine,
    probe_services,
    reset_schema,
    seed_tenant,
    write_json,
)
from codescope.integrations.github.api_client import (
    GitHubBranchHead,
    GitHubTreeEntry,
    GitHubTreeResult,
)
from codescope.services.repository_indexing import IndexRunReport, RepositoryIndexService

SCHEMA = "benchmark"
_TOPICS = (
    "ratelimit fixed_window redis lua client_ip",
    "webhooksig hmac sha256 signature digest constant_time",
    "pgvector cosine_distance embedding top_k similarity",
    "indexqueue claim lease skip_locked backoff attempt_count",
    "chunking overlap max_chars char_count line_splitter",
    "aivalidation structured findings severity confidence category",
    "authsession csrf double_submit cookie samesite password_hash",
    "metrics prometheus counter histogram outcome labels registry",
    "githubsync installation repositories tree_sha blob_text branch",
    "tenantscope organization_id repository_id composite_foreign_key",
    "errorhandling envelope code message details exception_handler",
    "publishing inline_comments superseded intent publication",
    "fileingest pull_request_files patch_missing synced_at blob_sha",
)


def synthetic_repository(file_count: int) -> dict[str, str]:
    """Build deterministic source-like files whose content varies by topic."""
    files: dict[str, str] = {}
    for index in range(file_count):
        topic = _TOPICS[index % len(_TOPICS)]
        path = f"src/module_{index % len(_TOPICS)}/file_{index:03d}.py"
        lines = [f"# {topic} fixture {index}"]
        for line in range(6):
            lines.append(
                f"def {topic.split()[0]}_{index}_{line}(value):\n"
                f"    # {topic} query token bucket signature retrieval\n"
                f"    return process_{topic.split()[0]}(value, {line})"
            )
        files[path] = "\n".join(lines) + "\n"
    return files


class _FakeTokenService:
    async def get_installation_access_token(self, github_installation_id: int):
        return SimpleNamespace(token="benchmark-installation-token")


class _FakeGitHubClient:
    def __init__(self, files: dict[str, str]) -> None:
        self._files = files
        self._by_sha: dict[str, str] = {
            hashlib.sha256((path + content).encode()).hexdigest(): content
            for path, content in files.items()
        }
        self._entries = [
            GitHubTreeEntry(
                path=path,
                entry_type="blob",
                sha=hashlib.sha256((path + content).encode()).hexdigest(),
                size=len(content.encode()),
            )
            for path, content in sorted(files.items())
        ]

    async def get_branch_head(self, full_name: str, branch: str) -> GitHubBranchHead:
        return GitHubBranchHead(commit_sha="c" * 40, tree_sha="t" * 40)

    async def get_repository_tree(self, full_name: str, tree_sha: str) -> GitHubTreeResult:
        return GitHubTreeResult(tree_sha=tree_sha, entries=list(self._entries), truncated=False)

    async def get_blob_text(self, full_name: str, sha: str) -> str | None:
        return self._by_sha.get(sha)

    async def aclose(self) -> None:
        return None


async def run_indexing_benchmark(
    *,
    database_url: str,
    redis_url: str = "",
    files: int = 60,
    runs: int = 3,
    schema: str = SCHEMA,
) -> dict[str, Any]:
    if files < 1 or runs < 1:
        raise ValueError("files and runs must be >= 1")
    synthetic_files = synthetic_repository(files)
    engine = make_engine(database_url, schema=schema)
    full_runs: list[dict[str, Any]] = []
    incremental: dict[str, Any] | None = None
    try:
        await reset_schema(engine, schema)
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        for run_index in range(runs):
            org_id, _, repo_id, _, _ = await seed_tenant(
                factory, slug_suffix=f"{schema}-index-{run_index}"
            )
            embedder = DeterministicEmbedder()
            github = _FakeGitHubClient(synthetic_files)
            service = RepositoryIndexService(
                _FakeTokenService(),
                embedder,
                client_factory=lambda _token, gh=github: gh,
            )
            async with factory() as session:
                started = time.perf_counter()
                report: IndexRunReport = await service.index_repository(
                    session, organization_id=org_id, repository_id=repo_id
                )
                await session.commit()
                wall_seconds = max(1e-9, time.perf_counter() - started)
            full_runs.append(
                {
                    "run": run_index + 1,
                    "duration_ms": round(wall_seconds * 1000, 3),
                    "files_indexed": report.files_indexed,
                    "chunks_written": report.chunks_written,
                    "files_per_second": round(report.files_indexed / wall_seconds, 2),
                    "chunks_per_second": round(report.chunks_written / wall_seconds, 2),
                    "embedding_calls": embedder.calls,
                    "texts_embedded": embedder.texts_embedded,
                }
            )
            if run_index == 0:
                async with factory() as session:
                    started = time.perf_counter()
                    noop_report = await service.index_repository(
                        session, organization_id=org_id, repository_id=repo_id
                    )
                    await session.commit()
                    noop_ms = elapsed_ms(started)
                incremental = {
                    "duration_ms": round(noop_ms, 3),
                    "files_unchanged": noop_report.files_unchanged,
                    "chunks_written": noop_report.chunks_written,
                }
            await service.aclose()
    finally:
        await engine.dispose()

    total_seconds = sum(run["duration_ms"] for run in full_runs) / 1000.0
    total_files = sum(run["files_indexed"] for run in full_runs)
    total_chunks = sum(run["chunks_written"] for run in full_runs)
    postgres_version, redis_version = await probe_services(database_url, redis_url)
    return {
        "benchmark": "indexing_throughput",
        "environment": environment_metadata(
            database_url=database_url,
            redis_url=redis_url,
            concurrency=1,
            methodology=(
                "Real RepositoryIndexService.index_repository with real PostgreSQL inserts "
                "and pgvector writes, fed by an in-memory GitHub tree/blob double and the "
                "offline deterministic embedder. Wall time includes service execution and "
                "session commit. Throughput = indexed files or written chunks / wall seconds. "
                "An incremental no-op run on unchanged tree SHAs is also measured."
            ),
            postgres_version=postgres_version,
            redis_version=redis_version,
        ),
        "dataset": {
            "synthetic_files_per_run": files,
            "full_runs": runs,
            "embedding_model": "benchmark-hash-v1 (offline test double)",
        },
        "full_run_latency_ms": latency_stats([run["duration_ms"] for run in full_runs]),
        "aggregate_throughput": {
            "total_files": total_files,
            "total_chunks": total_chunks,
            "total_wall_seconds": round(total_seconds, 3),
            "files_per_second": round(total_files / total_seconds, 2),
            "chunks_per_second": round(total_chunks / total_seconds, 2),
        },
        "incremental_noop": incremental,
        "full_runs": full_runs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--redis-url", default="")
    parser.add_argument("--files", type=int, default=60)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configure_benchmark_logging()
    result = asyncio.run(
        run_indexing_benchmark(
            database_url=args.database_url,
            redis_url=args.redis_url,
            files=args.files,
            runs=args.runs,
        )
    )
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
