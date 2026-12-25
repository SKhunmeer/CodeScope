"""Benchmark FastAPI endpoint latency (p50, p95, p99) against real PostgreSQL/Redis.

Uses the actual FastAPI app (create_app + lifespan + ASGI middleware) driven
in-process with httpx.ASGITransport. No network listener or production code
changes are required. Rate limiting is disabled for the benchmark so repeated
calls do not consume shared Redis counters.

Usage (from backend/):
    python -m benchmarks.bench_api --database-url ... --redis-url ...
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

import httpx

from benchmarks.common import (
    configure_benchmark_logging,
    elapsed_ms,
    environment_metadata,
    latency_stats,
    prepare_public_schema,
    probe_services,
    write_json,
)
from codescope.api.app import create_app
from codescope.config import Settings

_BENCH_SECRET = "benchmark-session-secret-not-used-in-production-0001"


def _guard_database(database_url: str) -> None:
    db_name = database_url.rsplit("/", 1)[-1].split("?", 1)[0].lower()
    if not ("bench" in db_name or "test" in db_name):
        raise ValueError(
            "API benchmark creates tables and a benchmark user; point it at a "
            "database whose name contains 'bench' or 'test'"
        )




async def _measure_endpoint(
    client: httpx.AsyncClient,
    path: str,
    *,
    iterations: int,
    concurrency: int,
    warmup: int,
) -> tuple[dict[str, Any], list[float]]:
    for _ in range(warmup):
        resp = await client.get(path)
        if resp.status_code != 200:
            raise RuntimeError(f"warmup failed for {path}: HTTP {resp.status_code}")

    semaphore = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []
    statuses: dict[str, int] = {}

    async def one() -> None:
        async with semaphore:
            started = time.perf_counter()
            resp = await client.get(path)
            latencies_ms.append(elapsed_ms(started))
            status = str(resp.status_code)
            statuses[status] = statuses.get(status, 0) + 1

    await asyncio.gather(*(one() for _ in range(iterations)))
    stats = latency_stats(latencies_ms)
    endpoint = {
        "path": path if "/overview" not in path else "/api/v1/organizations/{org_id}/overview",
        "statuses": statuses,
        "errors": sum(count for status, count in statuses.items() if not status.startswith("2")),
        **stats,
    }
    return endpoint, latencies_ms


async def run_api_benchmark(
    *,
    database_url: str,
    redis_url: str,
    iterations: int = 60,
    concurrency: int = 8,
    warmup: int = 3,
) -> dict[str, Any]:
    _guard_database(database_url)
    await prepare_public_schema(database_url)
    settings = Settings(
        environment="test",
        database_url=database_url,
        redis_url=redis_url,
        dashboard_session_secret=_BENCH_SECRET,
        otel_enabled=False,
        metrics_enabled=True,
        rate_limit_enabled=False,
        log_level="WARNING",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://benchmark.local", timeout=30.0
        ) as client:
            register = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"bench-{uuid.uuid4().hex[:10]}@codescope.local",
                    "display_name": "Benchmark User",
                    "organization_name": "Benchmark Org",
                    "password": "BenchmarkPassword!123",
                },
            )
            if register.status_code not in (200, 201):
                raise RuntimeError(f"benchmark register failed: HTTP {register.status_code}")
            me = await client.get("/api/v1/auth/me")
            if me.status_code != 200:
                raise RuntimeError(f"benchmark auth/me failed: HTTP {me.status_code}")
            org_id = me.json()["organizations"][0]["id"]

            paths = (
                "/health",
                "/health/ready",
                "/metrics",
                "/api/v1/auth/me",
                f"/api/v1/organizations/{org_id}/overview",
            )
            measurements = [
                await _measure_endpoint(
                    client, path, iterations=iterations, concurrency=concurrency, warmup=warmup
                )
                for path in paths
            ]
            endpoints = [item[0] for item in measurements]
            pooled_latencies = [value for _, values in measurements for value in values]

    postgres_version, redis_version = await probe_services(database_url, redis_url)
    return {
        "benchmark": "api_latency",
        "environment": environment_metadata(
            database_url=database_url,
            redis_url=redis_url,
            concurrency=concurrency,
            methodology=(
                "In-process ASGI via httpx.ASGITransport against the real FastAPI app "
                "and its middleware/lifespan, with real PostgreSQL and Redis. "
                "Requests per endpoint are issued with a bounded asyncio semaphore; "
                "latency is client-observed wall time in ms (nearest-rank percentiles). "
                "Warmup requests are excluded. Rate limiting and OTLP export are disabled."
            ),
            postgres_version=postgres_version,
            redis_version=redis_version,
        ),
        "parameters": {
            "iterations_per_endpoint": iterations,
            "warmup_per_endpoint": warmup,
            "concurrency": concurrency,
            "endpoints": len(endpoints),
            "total_requests": len(endpoints) * iterations,
        },
        "endpoints": endpoints,
        "pooled_latency_ms": latency_stats(pooled_latencies),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--redis-url", required=True)
    parser.add_argument("--iterations", type=int, default=60)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    configure_benchmark_logging()
    result = asyncio.run(
        run_api_benchmark(
            database_url=args.database_url,
            redis_url=args.redis_url,
            iterations=args.iterations,
            concurrency=args.concurrency,
        )
    )
    if args.output:
        write_json(args.output, result)
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
