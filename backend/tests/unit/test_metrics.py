"""Unit tests for Prometheus metric catalog, label discipline, and fail-open behavior (Task 12)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from codescope.ai.providers import AIProviderRateLimitError
from codescope.api.middleware import _route_template
from codescope.infrastructure.database.models.repository_index import CodeChunk
from codescope.observability import metrics as metrics_mod
from codescope.rag.retrieval import RetrievalError, RetrievalService

EXPECTED_METRICS = (
    "codescope_http_requests_total",
    "codescope_http_request_duration_seconds",
    "codescope_database_up",
    "codescope_redis_up",
    "codescope_github_review_publications_total",
    "codescope_webhook_receipts_total",
    "codescope_ai_reviews_total",
    "codescope_rag_index_jobs_submitted_total",
    "codescope_rag_index_runs_total",
    "codescope_rag_index_duration_seconds",
    "codescope_rag_index_files_processed_total",
    "codescope_rag_index_chunks_processed_total",
    "codescope_rag_retrieval_total",
    "codescope_rag_retrieval_duration_seconds",
    "codescope_rag_retrieval_chunks",
    "codescope_rag_retrieval_empty_total",
    "codescope_rag_retrieval_similarity",
    "codescope_rag_review_context_total",
    "codescope_rag_review_chunks",
    "codescope_rag_review_context_duration_seconds",
    "codescope_embeddings_requests_total",
    "codescope_langsmith_traces_total",
)

_SENSITIVE = "tenant-7f3a/repo-secret?token=SUPER_SECRET_VALUE&pr=42"

_METRIC_GLOBALS = (
    "_http_requests_total",
    "_http_duration",
    "_database_up",
    "_redis_up",
    "_github_review_publications_total",
    "_webhook_receipts_total",
    "_ai_reviews_total",
    "_rag_index_runs_total",
    "_rag_index_duration",
    "_rag_retrieval_total",
    "_rag_retrieval_duration",
    "_embeddings_requests_total",
    "_langsmith_traces_total",
    "_rag_index_jobs_submitted_total",
    "_rag_index_files_processed_total",
    "_rag_index_chunks_processed_total",
    "_rag_retrieval_chunks",
    "_rag_retrieval_empty_total",
    "_rag_retrieval_similarity",
    "_rag_review_context_total",
    "_rag_review_chunks",
    "_rag_review_context_duration",
)


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    return metrics_mod.REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture(autouse=True)
def _initialised_metrics():
    assert metrics_mod.init_metrics() is metrics_mod.REGISTRY
    return metrics_mod.REGISTRY


def test_init_metrics_is_idempotent_and_exposes_full_catalog() -> None:
    assert metrics_mod.init_metrics() is metrics_mod.REGISTRY
    rendered = metrics_mod.render_metrics().decode()
    for name in EXPECTED_METRICS:
        assert name in rendered


def test_outcome_labels_are_bounded_and_never_leak_sensitive_values() -> None:
    recorders = (
        metrics_mod.record_github_review_publication,
        metrics_mod.record_webhook_receipt,
        metrics_mod.record_ai_review,
        metrics_mod.record_rag_index_run,
        metrics_mod.record_rag_retrieval,
        metrics_mod.record_rag_review_context,
        metrics_mod.record_embedding_request,
        metrics_mod.record_langsmith_trace,
    )
    for record in recorders:
        record(_SENSITIVE)

    rendered = metrics_mod.render_metrics().decode()
    assert "SUPER_SECRET_VALUE" not in rendered
    assert "tenant-7f3a" not in rendered
    for family in (
        "codescope_github_review_publications_total",
        "codescope_webhook_receipts_total",
        "codescope_ai_reviews_total",
        "codescope_rag_index_runs_total",
        "codescope_rag_retrieval_total",
        "codescope_rag_review_context_total",
        "codescope_embeddings_requests_total",
        "codescope_langsmith_traces_total",
    ):
        assert _sample(family, {"outcome": "other"}) >= 1.0
        labels = {
            sample.labels["outcome"]
            for metric in metrics_mod.REGISTRY.collect()
            if metric.name == family
            for sample in metric.samples
            if "outcome" in sample.labels
        }
        assert labels <= set(metrics_mod._OUTCOMES[family.removeprefix("codescope_")]) | {"other"}


def test_http_route_label_never_contains_unmatched_raw_path() -> None:
    route = _route_template({"path": "/health/unknown-secret-123"})
    assert route == "unknown"
    assert _route_template({"path": "/ignored", "route": SimpleNamespace(path="/health/{name}")}) == "/health/{name}"
    metrics_mod.record_http_request("GET", route, 404, 0.01)
    rendered = metrics_mod.render_metrics().decode()
    assert "unknown-secret-123" not in rendered
    assert _sample("codescope_http_requests_total", {"method": "GET", "route": "unknown", "status": "404"}) >= 1.0


def test_recorders_are_noops_when_metrics_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _METRIC_GLOBALS:
        monkeypatch.setattr(metrics_mod, name, None)

    metrics_mod.record_github_review_publication("published")
    metrics_mod.record_webhook_receipt("completed")
    metrics_mod.record_ai_review("completed")
    metrics_mod.record_rag_index_submitted()
    metrics_mod.record_rag_index_run("ok", 0.1)
    metrics_mod.record_rag_index_processed(files=2, chunks=3)
    metrics_mod.record_rag_retrieval("ok", 0.1, chunks=1, similarities=[0.9])
    metrics_mod.record_rag_review_context("available", chunks=1, duration_seconds=0.1)
    metrics_mod.record_embedding_request("ok")
    metrics_mod.record_langsmith_trace("ok")
    metrics_mod.record_http_request("GET", "/health", 200, 0.01)
    metrics_mod.set_database_up(True)
    metrics_mod.set_redis_up(False)


def test_recorders_swallow_prometheus_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenMetric:
        def labels(self, **kwargs):
            raise RuntimeError("prometheus unavailable")

        def inc(self, amount=1):
            raise RuntimeError("prometheus unavailable")

        def observe(self, amount):
            raise RuntimeError("prometheus unavailable")

        def set(self, value):
            raise RuntimeError("prometheus unavailable")

    for name in _METRIC_GLOBALS:
        monkeypatch.setattr(metrics_mod, name, BrokenMetric())

    metrics_mod.record_github_review_publication("published")
    metrics_mod.record_webhook_receipt("completed")
    metrics_mod.record_ai_review("completed")
    metrics_mod.record_rag_index_submitted()
    metrics_mod.record_rag_index_run("ok", 0.1)
    metrics_mod.record_rag_index_processed(files=2, chunks=3)
    metrics_mod.record_rag_retrieval("ok", 0.1, chunks=1, similarities=[0.9])
    metrics_mod.record_rag_review_context("available", chunks=1, duration_seconds=0.1)
    metrics_mod.record_embedding_request("ok")
    metrics_mod.record_langsmith_trace("ok")
    metrics_mod.record_http_request("GET", "/health", 200, 0.01)
    metrics_mod.set_database_up(True)
    metrics_mod.set_redis_up(False)


class _FakeEmbeddings:
    provider_name = "fake"
    model_name = "fake-embed"
    dimensions = 1536

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.error is not None:
            raise self.error
        return [[0.01] * self.dimensions for _ in texts]


class _FakeResult:
    def __init__(self, rows: list[tuple[CodeChunk, float]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[CodeChunk, float]]:
        return self._rows


class _FakeSession:
    bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def __init__(self, rows: list[tuple[CodeChunk, float]]) -> None:
        self._rows = rows

    async def execute(self, stmt):
        return _FakeResult(self._rows)


def _chunk(path: str) -> CodeChunk:
    org_id, repo_id = uuid.uuid4(), uuid.uuid4()
    return CodeChunk(
        organization_id=org_id,
        repository_id=repo_id,
        file_path=path,
        chunk_index=0,
        start_line=1,
        end_line=3,
        symbol=None,
        content="def example(): pass",
        content_hash="h" * 64,
        embedding=[0.01] * 1536,
    )


async def test_retrieval_instruments_success_chunks_similarity_and_failure_duration() -> None:
    org_id, repo_id = uuid.uuid4(), uuid.uuid4()
    session = _FakeSession([(_chunk("src/a.py"), 0.1), (_chunk("src/b.py"), 0.7)])
    service = RetrievalService(_FakeEmbeddings())

    ok_before = _sample("codescope_rag_retrieval_total", {"outcome": "ok"})
    count_before = _sample("codescope_rag_retrieval_duration_seconds_count")
    chunks_before = _sample("codescope_rag_retrieval_chunks_count")
    sim_before = _sample("codescope_rag_retrieval_similarity_count")
    empty_before = _sample("codescope_rag_retrieval_empty_total")

    results = await service.retrieve(
        session, organization_id=org_id, repository_id=repo_id, query="find risky()"
    )
    assert len(results) == 2
    assert _sample("codescope_rag_retrieval_total", {"outcome": "ok"}) == ok_before + 1
    assert _sample("codescope_rag_retrieval_duration_seconds_count") == count_before + 1
    assert _sample("codescope_rag_retrieval_chunks_count") == chunks_before + 1
    assert _sample("codescope_rag_retrieval_similarity_count") == sim_before + 2
    assert _sample("codescope_rag_retrieval_empty_total") == empty_before

    empty_service = RetrievalService(_FakeEmbeddings())
    empty_before = _sample("codescope_rag_retrieval_empty_total")
    assert await empty_service.retrieve(
        _FakeSession([]), organization_id=org_id, repository_id=repo_id, query="nothing"
    ) == []
    assert _sample("codescope_rag_retrieval_empty_total") == empty_before + 1

    failed = RetrievalService(_FakeEmbeddings(AIProviderRateLimitError()))
    count_before = _sample("codescope_rag_retrieval_duration_seconds_count")
    rate_before = _sample(
        "codescope_rag_retrieval_total", {"outcome": "embedding_rate_limited"}
    )
    with pytest.raises(RetrievalError, match="embedding_rate_limited"):
        await failed.retrieve(
            _FakeSession([]), organization_id=org_id, repository_id=repo_id, query="find"
        )
    assert (
        _sample("codescope_rag_retrieval_total", {"outcome": "embedding_rate_limited"})
        == rate_before + 1
    )
    assert _sample("codescope_rag_retrieval_duration_seconds_count") == count_before + 1


def test_index_submitted_processed_and_run_metrics() -> None:
    submitted_before = _sample("codescope_rag_index_jobs_submitted_total")
    runs_before = _sample("codescope_rag_index_runs_total", {"outcome": "ok"})
    duration_before = _sample("codescope_rag_index_duration_seconds_count")
    files_before = _sample("codescope_rag_index_files_processed_total")
    chunks_before = _sample("codescope_rag_index_chunks_processed_total")

    metrics_mod.record_rag_index_submitted()
    metrics_mod.record_rag_index_run("ok", 0.25)
    metrics_mod.record_rag_index_processed(files=3, chunks=12)

    assert _sample("codescope_rag_index_jobs_submitted_total") == submitted_before + 1
    assert _sample("codescope_rag_index_runs_total", {"outcome": "ok"}) == runs_before + 1
    assert _sample("codescope_rag_index_duration_seconds_count") == duration_before + 1
    assert _sample("codescope_rag_index_files_processed_total") == files_before + 3
    assert _sample("codescope_rag_index_chunks_processed_total") == chunks_before + 12
