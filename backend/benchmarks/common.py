"""Shared helpers for Task 13 benchmarks: timing, environment, doubles, reports.

Nothing in this module is imported by production code (``src/codescope``).
The deterministic embedder and review provider are offline test doubles used
so runs are reproducible without paid API credentials; they are explicitly
labelled as such in every report.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import sys
import time
import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from codescope.ai.providers import AIReviewOutput
from codescope.infrastructure.database.models.repository_index import EMBEDDING_DIMENSIONS

_TOKEN_RE = re.compile(r"[a-z0-9]+")
RESULTS_DIR = Path(__file__).resolve().parent / "results"
DATA_DIR = Path(__file__).resolve().parent / "data"


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in [0, 1]) on a sequence of measurements."""
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be in [0, 1]")
    ordered = sorted(values)
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[rank - 1]


def latency_stats(values_ms: Sequence[float]) -> dict[str, float | int]:
    """Return count/min/mean/p50/p95/p99/max in milliseconds."""
    if not values_ms:
        raise ValueError("latency_stats requires at least one value")
    return {
        "count": len(values_ms),
        "min_ms": round(min(values_ms), 3),
        "mean_ms": round(sum(values_ms) / len(values_ms), 3),
        "p50_ms": round(percentile(values_ms, 0.50), 3),
        "p95_ms": round(percentile(values_ms, 0.95), 3),
        "p99_ms": round(percentile(values_ms, 0.99), 3),
        "max_ms": round(max(values_ms), 3),
    }


def elapsed_ms(started: float) -> float:
    """Milliseconds since a ``time.perf_counter()`` start value."""
    return (time.perf_counter() - started) * 1000.0


def evaluation_metrics(
    rankings: Sequence[Sequence[str]],
    relevant_by_query: Sequence[set[str]],
    *,
    k: int = 5,
) -> dict[str, float]:
    """Macro-average Recall@k, Precision@k, and MRR@k over graded queries.

    Each query has a set of relevant chunk ids; a ranking is the ordered list
    of retrieved ids (truncated to ``k``). Recall@k is the fraction of that
    query's relevant ids found in the top k, Precision@k the fraction of the
    top k that are relevant, and MRR@k the reciprocal rank of the first
    relevant hit (0 when none). Scores are averaged uniformly over queries.
    """
    if not rankings or len(rankings) != len(relevant_by_query):
        raise ValueError("rankings and relevant_by_query must be non-empty and equal length")
    recalls: list[float] = []
    precisions: list[float] = []
    reciprocal_ranks: list[float] = []
    for ranking, relevant in zip(rankings, relevant_by_query, strict=True):
        top = list(ranking)[:k]
        hits = sum(1 for item in top if item in relevant)
        recalls.append(hits / len(relevant) if relevant else 0.0)
        precisions.append(hits / k if k > 0 else 0.0)
        first_rank = next((i + 1 for i, item in enumerate(top) if item in relevant), None)
        reciprocal_ranks.append(1.0 / first_rank if first_rank is not None else 0.0)
    n = len(rankings)
    return {
        f"recall@{k}": round(sum(recalls) / n, 4),
        f"precision@{k}": round(sum(precisions) / n, 4),
        f"mrr@{k}": round(sum(reciprocal_ranks) / n, 4),
    }


def environment_metadata(
    *,
    database_url: str,
    redis_url: str,
    concurrency: int,
    methodology: str,
    postgres_version: str | None = None,
    redis_version: str | None = None,
) -> dict[str, Any]:
    """Record the runtime environment without leaking credentials or secrets."""
    return {
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "cpu_count": os.cpu_count(),
        "database_dialect": "postgresql+pgvector",
        "database_host": _safe_host(database_url),
        "postgres_version": postgres_version,
        "redis_host": _safe_host(redis_url),
        "redis_version": redis_version,
        "concurrency": concurrency,
        "methodology": methodology,
        "external_apis": "none (deterministic offline test doubles for GitHub, embeddings, LLM)",
    }


def _safe_host(url: str) -> str:
    """Extract host:port only; never include userinfo, password, path, or query."""
    if "://" not in url:
        return "unknown"
    rest = url.split("://", 1)[1]
    authority = rest.split("/", 1)[0].rsplit("@", 1)[-1]
    return authority or "unknown"


async def probe_services(database_url: str, redis_url: str) -> tuple[str | None, str | None]:
    """Read PostgreSQL and Redis versions; return (postgres_version, redis_version)."""
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            postgres_version = (await conn.execute(text("SELECT version()"))).scalar_one()
    finally:
        await engine.dispose()

    redis_version: str | None = None
    try:
        import redis.asyncio as redis

        client = redis.from_url(redis_url)
        try:
            info = await client.info("server")
            redis_version = str(info.get("redis_version") or "unknown")
        finally:
            await client.aclose()
    except Exception:  # noqa: BLE001 - Redis absence is recorded, never fatal for DB benchmarks
        redis_version = None
    return str(postgres_version), redis_version


def make_engine(database_url: str, *, schema: str) -> AsyncEngine:
    """Build an async engine whose search_path prefers an isolated schema."""
    return create_async_engine(
        database_url,
        connect_args={"server_settings": {"search_path": f"{schema}, public"}},
        pool_pre_ping=True,
    )


def _create_tables_in_schema(conn, schema: str) -> None:
    """Create benchmark tables explicitly in ``schema``, restoring metadata."""
    from codescope.infrastructure.database.models import Base

    tables = list(Base.metadata.tables.values())
    previous = [(table, table.schema) for table in tables]
    try:
        for table in tables:
            table.schema = schema
        Base.metadata.create_all(bind=conn, tables=tables, checkfirst=False)
    finally:
        for table, old_schema in previous:
            table.schema = old_schema


async def _ensure_vector_in_public(conn) -> None:
    """Put the pgvector extension in public so VECTOR(1536) resolves everywhere."""
    namespace = (
        await conn.execute(
            text(
                "SELECT n.nspname FROM pg_extension e "
                "JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
            )
        )
    ).scalar_one_or_none()
    if namespace == "public":
        return
    if namespace is not None:
        await conn.execute(text("DROP EXTENSION vector CASCADE"))
    await conn.execute(text("CREATE EXTENSION vector WITH SCHEMA public"))


async def reset_schema(engine: AsyncEngine, schema: str) -> None:
    """Create a clean isolated schema for benchmark fixtures only.

    Only ``DROP SCHEMA <schema> CASCADE`` on the dedicated benchmark schema
    is issued; application schemas and tables are never touched. The pgvector
    extension lives in ``public`` so ``VECTOR(1536)`` resolves while all
    benchmark tables are created explicitly inside ``schema``.
    """
    if not re.fullmatch(r"[a-z][a-z0-9_]*", schema):
        raise ValueError("invalid benchmark schema name")

    async with engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await _ensure_vector_in_public(conn)
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
        await conn.run_sync(_create_tables_in_schema, schema)


async def prepare_public_schema(database_url: str) -> None:
    """Reset the public schema of a dedicated benchmark database for API tests.

    Refuses any database whose name does not contain 'bench' or 'test'.
    """
    db_name = database_url.rsplit("/", 1)[-1].split("?", 1)[0].lower()
    if not ("bench" in db_name or "test" in db_name):
        raise ValueError("refusing to reset public schema outside a benchmark/test database")
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
            await _ensure_vector_in_public(conn)
            await conn.run_sync(_create_tables_in_schema, "public")
    finally:
        await engine.dispose()


class DeterministicEmbedder:
    """Offline 1536-dim hashed bag-of-words embedder (benchmark test double).

    Tokens are lowercased alphanumeric words. Each token maps via BLAKE2b to
    a bucket in [0, dimensions) with a deterministic sign; term frequencies
    use sublinear weighting and the result is L2-normalized. This produces
    reproducible cosine rankings on pgvector without any network call. It is
    NOT a production semantic embedding model.
    """

    provider_name = "benchmark-lexical"
    model_name = "benchmark-hash-v1"
    dimensions = EMBEDDING_DIMENSIONS

    def __init__(self) -> None:
        self.calls = 0
        self.texts_embedded = 0

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        counts: dict[str, int] = {}
        for token in _TOKEN_RE.findall(text.lower()):
            if len(token) < 2:
                continue
            counts[token] = counts.get(token, 0) + 1
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.texts_embedded += len(texts)
        return [self.embed(text) for text in texts]

    async def aclose(self) -> None:
        return None


class DeterministicReviewProvider:
    """Offline structured-output provider (benchmark test double).

    Returns a valid single-finding review JSON referencing the first filename
    found in the prompt. No network calls or API keys.
    """

    provider_name = "benchmark-deterministic"
    model_name = "benchmark-review-v1"

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_chars = 0

    async def complete_review(self, *, system_prompt: str, user_prompt: str) -> AIReviewOutput:
        self.calls += 1
        self.prompt_chars += len(user_prompt)
        match = re.search(r"(?m)^--- FILE:\s*(\S+)", user_prompt)
        filename = match.group(1) if match else "src/app.py"
        payload = {
            "summary": "Deterministic benchmark review.",
            "findings": [
                {
                    "filename": filename,
                    "line_start": 1,
                    "line_end": 1,
                    "severity": "low",
                    "category": "logic",
                    "title": "Benchmark finding",
                    "explanation": "Generated offline for reproducible timing.",
                    "evidence": "+benchmark()",
                    "suggested_fix": "No production change.",
                    "confidence": 50,
                }
            ],
        }
        return AIReviewOutput(
            text=json.dumps(payload),
            provider_name=self.provider_name,
            model_name=self.model_name,
        )

    async def aclose(self) -> None:
        return None


async def seed_tenant(
    session_factory: async_sessionmaker, *, slug_suffix: str
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, int, int]:
    """Insert one organization, installation, and repository for benchmark fixtures."""
    from codescope.infrastructure.database.models import (
        GitHubInstallation,
        Organization,
        Repository,
    )

    async with session_factory() as session:
        async with session.begin():
            org = Organization(name="Benchmark Org", slug=f"bench-{slug_suffix}", status="active")
            session.add(org)
            await session.flush()
            suffix_int = int.from_bytes(hashlib.blake2b(slug_suffix.encode(), digest_size=4).digest(), "big")
            github_installation_id = 700000 + suffix_int % 100000
            github_repository_id = 800000 + suffix_int % 100000
            inst = GitHubInstallation(
                organization_id=org.id,
                github_installation_id=github_installation_id,
                account_login="bench",
                account_type="Organization",
                installation_status="active",
            )
            session.add(inst)
            await session.flush()
            repo = Repository(
                organization_id=org.id,
                github_installation_id=inst.id,
                github_repository_id=github_repository_id,
                name="bench-repo",
                full_name="bench/bench-repo",
                default_branch="main",
                is_private=False,
                repository_status="active",
            )
            session.add(repo)
            await session.flush()
            return org.id, inst.id, repo.id, github_installation_id, github_repository_id


def configure_benchmark_logging() -> None:
    """Keep benchmark stdout clean JSON by suppressing INFO application logs."""
    from codescope.observability.logging import configure_logging

    configure_logging(log_level="WARNING", log_format="json")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def flatten(items: Iterable[list[Any]]) -> list[Any]:
    return [item for group in items for item in group]
