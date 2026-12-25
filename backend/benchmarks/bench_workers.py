"""Benchmark concurrent background review-job handling and success rate.

Enqueues real ``github_webhook_receipts`` rows in PostgreSQL and drives the
real ``WebhookWorker`` + ``WebhookDispatcher`` + ``PullRequestReviewService``
pipeline with bounded worker concurrency. GitHub responses, embeddings, and
LLM output come from deterministic offline doubles.

Two scenarios are measured:

1. ``steady_state``: every delivery succeeds on its first attempt.
2. ``retry_recovery``: a fixed fraction of deliveries receive one injected
   ``GitHubTransientError`` on their first attempt and must recover through
   the worker's real retry/backoff path.

Usage (from backend/):
    python -m benchmarks.bench_workers --database-url ... --jobs 24 --concurrency 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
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
    GitHubWebhookReceipt,
    PullRequestReview,
)
from codescope.integrations.github.api_client import (
    GitHubPullRequestData,
    GitHubPullRequestFileData,
    GitHubPullRequestFilesResult,
)
from codescope.integrations.github_app.errors import GitHubTransientError
from codescope.rag.retrieval import RetrievalService
from codescope.services.pull_request_files import PullRequestFilesSyncService
from codescope.services.pull_request_reviews import PullRequestReviewService
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_worker import WebhookWorker, WorkerConfig

SCHEMA = "benchmark"
TERMINAL = frozenset({"completed", "failed", "ignored"})


class _FakeTokenService:
    async def get_installation_access_token(self, github_installation_id: int):
        return SimpleNamespace(token="benchmark-installation-token")


class _FakeGitHubClient:
    def __init__(self, *, pr_number: int, head_sha: str, fail_first_attempt: bool) -> None:
        self._pr_number = pr_number
        self._head_sha = head_sha
        self._fail_first_attempt = fail_first_attempt
        self._failed_once = False

    async def get_pull_request(self, full_name: str, number: int) -> GitHubPullRequestData:
        return GitHubPullRequestData(
            github_pr_id=f"BENCH_NODE_{number}",
            github_pr_number=number,
            title=f"Worker benchmark PR {number}: rate limit fixed window",
            state="open",
            merged=False,
            draft=False,
            head_ref=f"bench/{number}",
            head_sha=self._head_sha,
            base_ref="main",
            base_sha="0" * 40,
            changed_files=2,
        )

    async def list_pull_request_files(
        self, full_name: str, number: int, *, expected_total: int | None = None
    ) -> GitHubPullRequestFilesResult:
        if self._fail_first_attempt and not self._failed_once:
            self._failed_once = True
            raise GitHubTransientError("injected transient GitHub failure (benchmark)")
        return GitHubPullRequestFilesResult(
            files=[
                GitHubPullRequestFileData(
                    filename="src/ratelimit/fixed_window.py",
                    status="modified",
                    additions=4,
                    deletions=1,
                    changes=5,
                    patch=(
                        "@@ -1,2 +1,4 @@\n"
                        " def check_rate_limit(client_ip_hash, policy):\n"
                        "+    # fixed window redis lua increment\n"
                        "+    return redis_fixed_window(client_ip_hash, policy)\n"
                    ),
                ),
                GitHubPullRequestFileData(
                    filename="src/webhook/signature.py",
                    status="added",
                    additions=3,
                    deletions=0,
                    changes=3,
                    patch=(
                        "@@ -0,0 +1,3 @@\n"
                        "+def verify_signature(raw_body, secret):\n"
                        "+    return hmac_sha256(raw_body, secret)\n"
                    ),
                ),
            ],
            truncated=False,
            expected_total=expected_total,
        )

    async def aclose(self) -> None:
        return None


def _failure_targets(total: int, rate: float) -> set[int]:
    """Deterministic spread of job indices that fail once on their first attempt."""
    if rate <= 0:
        return set()
    count = int(round(total * rate))
    if count == 0:
        return set()
    return {int(i * total / count) for i in range(count)}


def _receipt_payload(
    *, github_installation_id: int, github_repository_id: int, pr_number: int, head_sha: str
) -> dict[str, Any]:
    return {
        "action": "opened",
        "installation": {
            "id": github_installation_id,
            "account": {"login": "bench", "type": "Organization"},
        },
        "repository": {"id": github_repository_id, "full_name": "bench/bench-repo"},
        "pull_request": {
            "node_id": f"BENCH_NODE_{pr_number}",
            "number": pr_number,
            "title": f"Worker benchmark PR {pr_number}: rate limit fixed window",
            "body": "Deterministic background job fixture.",
            "state": "open",
            "merged": False,
            "draft": False,
            "head": {"ref": f"bench/{pr_number}", "sha": head_sha},
            "base": {"ref": "main", "sha": "0" * 40},
            "user": {"login": "bench", "id": 1},
        },
    }


async def run_worker_scenario(
    *,
    database_url: str,
    jobs: int = 24,
    concurrency: int = 5,
    transient_failure_rate: float = 0.0,
    schema: str = SCHEMA,
    label: str = "steady_state",
) -> dict[str, Any]:
    if jobs < 1 or concurrency < 1 or not 0.0 <= transient_failure_rate <= 1.0:
        raise ValueError("invalid benchmark worker parameters")
    engine = make_engine(database_url, schema=schema)
    clients: dict[int, _FakeGitHubClient] = {}
    try:
        await reset_schema(engine, schema)
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import async_sessionmaker

        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        _, _, _, github_installation_id, github_repository_id = await seed_tenant(
            factory, slug_suffix=f"{schema}-{label}"
        )
        fail_indices = _failure_targets(jobs, transient_failure_rate)

        async with factory() as session:
            async with session.begin():
                for index in range(jobs):
                    pr_number = 2000 + index
                    head_sha = uuid.uuid5(uuid.NAMESPACE_URL, f"{schema}-pr-{index}").hex
                    clients[pr_number] = _FakeGitHubClient(
                        pr_number=pr_number,
                        head_sha=head_sha,
                        fail_first_attempt=index in fail_indices,
                    )
                    session.add(
                        GitHubWebhookReceipt(
                            github_delivery_id=f"bench-delivery-{schema}-{label}-{index}",
                            event_type="pull_request",
                            payload=_receipt_payload(
                                github_installation_id=github_installation_id,
                                github_repository_id=github_repository_id,
                                pr_number=pr_number,
                                head_sha=head_sha,
                            ),
                            payload_size_bytes=512,
                            github_installation_id=github_installation_id,
                            processing_status="received",
                        )
                    )

        provider = DeterministicReviewProvider()
        retrieval = RetrievalService(
            DeterministicEmbedder(), top_k=8, min_similarity=0.0, max_context_chars=12000
        )
        review_service = PullRequestReviewService(provider, retrieval=retrieval)
        # One immutable file-sync service per PR -> client: safe under concurrency.
        files_services = {
            pr_number: PullRequestFilesSyncService(
                _FakeTokenService(), client_factory=lambda _token, c=client: c
            )
            for pr_number, client in clients.items()
        }
        dispatcher = WebhookDispatcher(
            _FakeTokenService(),
            pr_review_service=review_service,
        )

        async def _files_for_pr(session, *, pull_request, github_installation_id, action):
            service = files_services.get(pull_request.github_pr_number)
            if service is None:
                raise RuntimeError("no benchmark GitHub client for PR")
            return await service.sync_pull_request_files(
                session,
                pull_request=pull_request,
                github_installation_id=github_installation_id,
                action=action,
            )

        dispatcher._pr_files = SimpleNamespace(sync_pull_request_files=_files_for_pr)  # type: ignore[assignment]

        config = WorkerConfig(
            poll_interval_seconds=0.01,
            batch_size=min(jobs, max(concurrency, concurrency * 2)),
            concurrency=concurrency,
            max_attempts=3,
            initial_retry_delay_seconds=0.01,
            max_retry_delay_seconds=0.05,
            stale_timeout_seconds=60.0,
        )
        worker = WebhookWorker(factory, dispatcher, config, worker_id=f"bench-{schema}-{label}")
        batch_latencies_ms: list[float] = []
        claimed_counts: list[int] = []
        started_all = time.perf_counter()
        for _ in range(60):
            async with factory() as session:
                statuses = list(
                    (
                        await session.execute(
                            select(GitHubWebhookReceipt.processing_status)
                        )
                    ).scalars().all()
                )
            if all(status in TERMINAL for status in statuses):
                break
            batch_started = time.perf_counter()
            claimed = await worker.run_once()
            batch_latencies_ms.append(elapsed_ms(batch_started))
            claimed_counts.append(claimed)
            if claimed == 0:
                await asyncio.sleep(0.02)
        total_wall_seconds = max(1e-9, time.perf_counter() - started_all)

        async with factory() as session:
            from sqlalchemy import func

            rows = (
                await session.execute(
                    select(
                        GitHubWebhookReceipt.processing_status,
                        GitHubWebhookReceipt.attempt_count,
                        GitHubWebhookReceipt.created_at,
                        GitHubWebhookReceipt.completed_at,
                    )
                )
            ).all()
            completed_reviews = int(
                (await session.execute(select(func.count()).select_from(PullRequestReview))).scalar_one()
            )
        await worker.aclose()
    finally:
        await engine.dispose()

    status_counts = Counter(str(row[0]) for row in rows)
    attempts = [int(row[1]) for row in rows]
    job_durations_ms = [
        (row[3] - row[2]).total_seconds() * 1000.0
        for row in rows
        if row[3] is not None and row[2] is not None
    ]
    success_rate = status_counts["completed"] / jobs
    postgres_version, redis_version = await probe_services(database_url, redis_url="")
    return {
        "benchmark": "concurrent_background_review_jobs",
        "scenario": label,
        "environment": environment_metadata(
            database_url=database_url,
            redis_url="",
            concurrency=concurrency,
            methodology=(
                "Real WebhookWorker.run_once batches over real PostgreSQL "
                "github_webhook_receipts rows (FOR UPDATE SKIP LOCKED claims), "
                "WebhookDispatcher, PR file ingestion, pgvector RAG retrieval, "
                "review persistence, and worker retry/backoff. Worker concurrency "
                "is bounded by WorkerConfig.concurrency; total wall time includes "
                "polling and injected retry delays. GitHub/LLM/embedder calls use "
                "deterministic offline doubles, not external APIs."
            ),
            postgres_version=postgres_version,
            redis_version=redis_version,
        ),
        "parameters": {
            "jobs": jobs,
            "concurrency": concurrency,
            "batch_size": config.batch_size,
            "max_attempts": config.max_attempts,
            "initial_retry_delay_seconds": config.initial_retry_delay_seconds,
            "injected_first_attempt_transient_failures": len(fail_indices),
        },
        "status_counts": dict(sorted(status_counts.items())),
        "success_rate": round(success_rate, 4),
        "jobs_per_second": round(jobs / total_wall_seconds, 2),
        "total_wall_seconds": round(total_wall_seconds, 3),
        "completed_reviews_persisted": completed_reviews,
        "mean_attempts_per_job": round(sum(attempts) / len(attempts), 3),
        "batches": len(batch_latencies_ms),
        "total_jobs_claimed": sum(claimed_counts),
        "batch_latency_ms": latency_stats(batch_latencies_ms),
        "completed_job_duration_ms": latency_stats(job_durations_ms) if job_durations_ms else None,
    }


async def run_worker_benchmark(
    *,
    database_url: str,
    jobs: int = 24,
    concurrency: int = 5,
    retry_failure_rate: float = 0.2,
) -> dict[str, Any]:
    steady = await run_worker_scenario(
        database_url=database_url,
        jobs=jobs,
        concurrency=concurrency,
        transient_failure_rate=0.0,
        label="steady_state",
    )
    retry = await run_worker_scenario(
        database_url=database_url,
        jobs=jobs,
        concurrency=concurrency,
        transient_failure_rate=retry_failure_rate,
        label="retry_recovery",
    )
    env = steady["environment"]
    env["concurrency"] = concurrency
    return {
        "benchmark": "concurrent_background_review_jobs",
        "environment": env,
        "parameters": {
            "jobs_per_scenario": jobs,
            "concurrency": concurrency,
            "scenarios": 2,
        },
        "scenarios": {"steady_state": steady, "retry_recovery": retry},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--jobs", type=int, default=24)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--retry-failure-rate", type=float, default=0.2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configure_benchmark_logging()
    result = asyncio.run(
        run_worker_benchmark(
            database_url=args.database_url,
            jobs=args.jobs,
            concurrency=args.concurrency,
            retry_failure_rate=args.retry_failure_rate,
        )
    )
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
