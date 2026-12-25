"""Unit tests for the Task 13 benchmark and RAG evaluation tooling."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from benchmarks.bench_workers import _failure_targets  # noqa: E402
from benchmarks.common import (  # noqa: E402
    DeterministicEmbedder,
    DeterministicReviewProvider,
    environment_metadata,
    evaluation_metrics,
    latency_stats,
    percentile,
    prepare_public_schema,
)
from benchmarks.dataset import load_dataset  # noqa: E402

_PROD_ROOT = _BACKEND_ROOT / "src" / "codescope"


def test_percentile_nearest_rank() -> None:
    values = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    assert percentile(values, 0.50) == 50.0
    assert percentile(values, 0.90) == 90.0
    assert percentile(values, 0.95) == 100.0
    assert percentile(values, 0.99) == 100.0
    assert percentile([7.0], 0.99) == 7.0
    with pytest.raises(ValueError):
        percentile([], 0.5)
    with pytest.raises(ValueError):
        percentile(values, 1.5)


def test_latency_stats_reports_count_and_percentiles() -> None:
    stats = latency_stats([1.0, 2.0, 3.0, 4.0, 5.0])
    assert stats == {
        "count": 5,
        "min_ms": 1.0,
        "mean_ms": 3.0,
        "p50_ms": 3.0,
        "p95_ms": 5.0,
        "p99_ms": 5.0,
        "max_ms": 5.0,
    }
    with pytest.raises(ValueError):
        latency_stats([])


def test_evaluation_metrics_recall_precision_mrr_at_5() -> None:
    rankings = [
        ["a", "b", "x", "y", "z"],  # both relevant at ranks 1 and 2
        ["x", "a", "y", "b", "z"],  # relevant at ranks 2 and 4
        ["x", "y", "z", "w", "v"],  # no relevant hits
    ]
    relevant = [{"a", "b"}, {"a", "b"}, {"a"}]
    scores = evaluation_metrics(rankings, relevant, k=5)
    assert scores == {
        "recall@5": round((1.0 + 1.0 + 0.0) / 3, 4),
        "precision@5": round((2 / 5 + 2 / 5 + 0.0) / 3, 4),
        "mrr@5": round((1.0 + 0.5 + 0.0) / 3, 4),
    }


def test_evaluation_metrics_rejects_mismatched_inputs() -> None:
    with pytest.raises(ValueError):
        evaluation_metrics([], [])
    with pytest.raises(ValueError):
        evaluation_metrics([["a"]], [{"a"}, {"b"}])


def test_rag_eval_dataset_integrity() -> None:
    dataset = load_dataset()
    assert dataset.name == "codescope-rag-eval-v1"
    assert dataset.corpus_size == 39
    assert dataset.query_count == 12
    assert dataset.graded_relevance_count == 33
    corpus_ids = {chunk.id for chunk in dataset.corpus}
    assert len(corpus_ids) == dataset.corpus_size
    assert len({query.id for query in dataset.queries}) == dataset.query_count
    for query in dataset.queries:
        assert query.relevant_ids
        assert query.relevant_ids <= corpus_ids
        assert query.query.strip()


def test_environment_metadata_omits_credentials_and_records_methodology() -> None:
    metadata = environment_metadata(
        database_url="postgresql+asyncpg://secret_user:secret_pass@localhost:5433/codescope_benchmark",
        redis_url="redis://redis_pass@localhost:6380/0",
        concurrency=5,
        methodology="In-process ASGI benchmark",
        postgres_version="PostgreSQL 17",
        redis_version="7.2",
    )
    assert metadata["database_host"] == "localhost:5433"
    assert metadata["redis_host"] == "localhost:6380"
    assert metadata["concurrency"] == 5
    assert metadata["methodology"] == "In-process ASGI benchmark"
    assert metadata["postgres_version"] == "PostgreSQL 17"
    assert metadata["redis_version"] == "7.2"
    serialized = json.dumps(metadata)
    assert "secret_pass" not in serialized
    assert "redis_pass" not in serialized
    assert "secret_user" not in serialized


def test_deterministic_embedder_is_reproducible_and_normalized() -> None:
    first = DeterministicEmbedder()
    second = DeterministicEmbedder()
    text = "fixed window rate limit Redis Lua client IP hash"
    left = first.embed(text)
    right = second.embed(text)
    assert left == right
    assert len(left) == first.dimensions
    assert math.isclose(sum(value * value for value in left), 1.0, rel_tol=1e-9)


@pytest.mark.asyncio
async def test_deterministic_review_provider_emits_valid_findings() -> None:
    from codescope.ai.providers import parse_review_output
    from codescope.ai.validation import validate_review_output

    provider = DeterministicReviewProvider()
    output = await provider.complete_review(
        system_prompt="system",
        user_prompt="--- FILE: src/ratelimit.py (status=modified, +2/-0) ---\n+pass",
    )
    parsed = parse_review_output(output.text)
    validated = validate_review_output(parsed, reviewed_filenames={"src/ratelimit.py"})
    assert provider.calls == 1
    assert validated.dropped == 0
    assert len(validated.findings) == 1
    assert validated.findings[0].filename == "src/ratelimit.py"


def test_failure_targets_are_bounded_and_deterministic() -> None:
    assert _failure_targets(20, 0.0) == set()
    assert _failure_targets(20, 0.2) == _failure_targets(20, 0.2)
    assert len(_failure_targets(20, 0.2)) == 4
    assert max(_failure_targets(20, 0.2)) < 20


@pytest.mark.asyncio
async def test_public_schema_reset_refuses_production_database() -> None:
    with pytest.raises(ValueError, match="benchmark/test database"):
        await prepare_public_schema(
            "postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
        )


def test_benchmark_tooling_is_not_imported_by_production_code() -> None:
    offenders = [
        str(path.relative_to(_BACKEND_ROOT))
        for path in _PROD_ROOT.rglob("*.py")
        if "benchmarks" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
