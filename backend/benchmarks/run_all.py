"""Run the complete Task 13 benchmark suite and write JSON reports.

All runs target a dedicated PostgreSQL database (name must contain 'bench'
or 'test'), use real PostgreSQL/pgvector and Redis, and replace paid external
APIs with deterministic offline doubles. Benchmarks are isolated in dedicated
PostgreSQL schemas so runs never touch application tables.

Usage (from backend/):
    PYTHONPATH=src:. .venv/bin/python -m benchmarks.run_all \
        --database-url postgresql+asyncpg://codescope:changeme@localhost:5433/codescope_benchmark \
        --redis-url redis://localhost:6380/0
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from benchmarks import bench_api, bench_indexing, bench_rag, bench_reviews, bench_workers
from benchmarks.common import RESULTS_DIR, configure_benchmark_logging, write_json


def _check_target_database(database_url: str) -> None:
    db_name = database_url.rsplit("/", 1)[-1].split("?", 1)[0].lower()
    if not ("bench" in db_name or "test" in db_name):
        raise ValueError(
            "benchmark suite requires a dedicated database whose name contains "
            "'bench' or 'test'"
        )


def summarize(results: dict[str, Any]) -> dict[str, Any]:
    """Extract a compact, truthful summary from the measured reports."""
    api = results["api"]
    rag = results["rag"]
    indexing = results["indexing"]
    reviews = results["reviews"]
    workers = results["workers"]
    steady = workers["scenarios"]["steady_state"]
    retry = workers["scenarios"]["retry_recovery"]
    return {
        "environment": api["environment"],
        "parameters": {
            "api": api["parameters"],
            "rag": rag["parameters"],
            "rag_dataset": rag["dataset"],
            "indexing": indexing["dataset"],
            "reviews": reviews["dataset"],
            "workers": workers["parameters"],
        },
        "api_pooled_latency_ms": api["pooled_latency_ms"],
        "api_endpoints": api["endpoints"],
        "rag_scores": rag["scores"],
        "rag_retrieval_latency_ms": rag["retrieval_latency_ms"],
        "rag_default_config_retrieval_latency_ms": rag["default_config_retrieval_latency_ms"],
        "indexing_aggregate_throughput": indexing["aggregate_throughput"],
        "indexing_incremental_noop": indexing["incremental_noop"],
        "end_to_end_review_latency_ms": reviews["end_to_end_latency_ms"],
        "end_to_end_review_persisted_reviews": reviews["persisted_reviews"],
        "end_to_end_review_persisted_findings": reviews["persisted_findings"],
        "worker_steady_state": {
            "success_rate": steady["success_rate"],
            "status_counts": steady["status_counts"],
            "jobs_per_second": steady["jobs_per_second"],
            "batch_latency_ms": steady["batch_latency_ms"],
            "mean_attempts_per_job": steady["mean_attempts_per_job"],
        },
        "worker_retry_recovery": {
            "success_rate": retry["success_rate"],
            "status_counts": retry["status_counts"],
            "jobs_per_second": retry["jobs_per_second"],
            "batch_latency_ms": retry["batch_latency_ms"],
            "mean_attempts_per_job": retry["mean_attempts_per_job"],
            "injected_first_attempt_failures": retry["parameters"][
                "injected_first_attempt_transient_failures"
            ],
        },
    }


async def run_suite(
    *,
    database_url: str,
    redis_url: str,
    api_iterations: int,
    api_concurrency: int,
    rag_repeats: int,
    index_files: int,
    index_runs: int,
    review_prs: int,
    review_files: int,
    worker_jobs: int,
    worker_concurrency: int,
    retry_failure_rate: float,
    output_dir: Path,
) -> dict[str, Any]:
    _check_target_database(database_url)
    configure_benchmark_logging()
    output_dir.mkdir(parents=True, exist_ok=True)

    # API benchmark first: it resets the public schema of the dedicated DB.
    results: dict[str, Any] = {}
    results["api"] = await bench_api.run_api_benchmark(
        database_url=database_url,
        redis_url=redis_url,
        iterations=api_iterations,
        concurrency=api_concurrency,
    )
    results["rag"] = await bench_rag.run_rag_benchmark(
        database_url=database_url,
        redis_url=redis_url,
        repeats=rag_repeats,
    )
    results["indexing"] = await bench_indexing.run_indexing_benchmark(
        database_url=database_url,
        redis_url=redis_url,
        files=index_files,
        runs=index_runs,
    )
    results["reviews"] = await bench_reviews.run_review_benchmark(
        database_url=database_url,
        redis_url=redis_url,
        prs=review_prs,
        files_per_pr=review_files,
    )
    results["workers"] = await bench_workers.run_worker_benchmark(
        database_url=database_url,
        jobs=worker_jobs,
        concurrency=worker_concurrency,
        retry_failure_rate=retry_failure_rate,
    )
    for name, payload in results.items():
        write_json(output_dir / f"{name}.json", payload)
    summary = summarize(results)
    write_json(output_dir / "summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--redis-url", required=True)
    parser.add_argument("--api-iterations", type=int, default=60)
    parser.add_argument("--api-concurrency", type=int, default=8)
    parser.add_argument("--rag-repeats", type=int, default=5)
    parser.add_argument("--index-files", type=int, default=60)
    parser.add_argument("--index-runs", type=int, default=3)
    parser.add_argument("--review-prs", type=int, default=12)
    parser.add_argument("--review-files", type=int, default=6)
    parser.add_argument("--worker-jobs", type=int, default=24)
    parser.add_argument("--worker-concurrency", type=int, default=5)
    parser.add_argument("--retry-failure-rate", type=float, default=0.2)
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)
    summary = asyncio.run(
        run_suite(
            database_url=args.database_url,
            redis_url=args.redis_url,
            api_iterations=args.api_iterations,
            api_concurrency=args.api_concurrency,
            rag_repeats=args.rag_repeats,
            index_files=args.index_files,
            index_runs=args.index_runs,
            review_prs=args.review_prs,
            review_files=args.review_files,
            worker_jobs=args.worker_jobs,
            worker_concurrency=args.worker_concurrency,
            retry_failure_rate=args.retry_failure_rate,
            output_dir=args.output_dir,
        )
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
