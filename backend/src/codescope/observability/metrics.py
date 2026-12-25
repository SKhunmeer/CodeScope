"""
Prometheus metrics foundation.

Exposed at GET /metrics in Prometheus text exposition format.
Cardinality discipline: labels are limited to method, route template
(never raw paths), and status class/code. No user ids, repo names,
or URLs in labels.

Milestone 0 metrics:
- codescope_http_requests_total            (counter)  method, route, status
- codescope_http_request_duration_seconds  (histogram) method, route, status
- codescope_database_up                    (gauge)   1 = reachable, 0 = not
- codescope_redis_up                       (gauge)   1 = reachable, 0 = not

RAG and AI pipeline metrics (see docs/observability.md):
- codescope_webhook_receipts_total             (counter)  outcome
- codescope_github_review_publications_total   (counter)  outcome
- codescope_ai_reviews_total                   (counter)  outcome
- codescope_rag_index_jobs_submitted_total     (counter)  none
- codescope_rag_index_runs_total               (counter)  outcome ok|error
- codescope_rag_index_duration_seconds         (histogram)
- codescope_rag_index_files_processed_total    (counter)
- codescope_rag_index_chunks_processed_total   (counter)
- codescope_rag_retrieval_total                (counter)  outcome
- codescope_rag_retrieval_duration_seconds     (histogram)
- codescope_rag_retrieval_chunks               (histogram) retrieved chunks
- codescope_rag_retrieval_empty_total          (counter)
- codescope_rag_retrieval_similarity           (histogram) 0..1
- codescope_rag_review_context_total           (counter)  outcome
- codescope_rag_review_chunks                  (histogram) chunks injected
- codescope_rag_review_context_duration_seconds (histogram)
- codescope_embeddings_requests_total          (counter)  outcome
- codescope_langsmith_traces_total             (counter)  outcome

All RAG labels are bounded enums enforced by an outcome allowlist. Tenant
ids, repository names, PR and user ids, file paths, and query text never
appear in labels. Every recorder swallows its own errors so instrumentation
cannot break HTTP requests, webhook processing, indexing, or review.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from codescope.observability.logging import get_logger

logger = get_logger(__name__)

REGISTRY = CollectorRegistry()

# Guards against double-registration when the app factory runs twice (tests).
_http_requests_total: Counter | None = None
_http_duration: Histogram | None = None
_database_up: Gauge | None = None
_redis_up: Gauge | None = None
_github_review_publications_total: Counter | None = None
_webhook_receipts_total: Counter | None = None
_ai_reviews_total: Counter | None = None
_rag_index_runs_total: Counter | None = None
_rag_index_duration: Histogram | None = None
_rag_retrieval_total: Counter | None = None
_rag_retrieval_duration: Histogram | None = None
_embeddings_requests_total: Counter | None = None
_langsmith_traces_total: Counter | None = None
_rag_index_jobs_submitted_total: Counter | None = None
_rag_index_files_processed_total: Counter | None = None
_rag_index_chunks_processed_total: Counter | None = None
_rag_retrieval_chunks: Histogram | None = None
_rag_retrieval_empty_total: Counter | None = None
_rag_retrieval_similarity: Histogram | None = None
_rag_review_context_total: Counter | None = None
_rag_review_chunks: Histogram | None = None
_rag_review_context_duration: Histogram | None = None


# Bounded outcome label vocabularies (callsites use only these values).
# Anything else maps to "other" so unexpected text can never inflate
# cardinality or leak tenant/repository/PR identifiers into labels.
_OUTCOMES: dict[str, frozenset[str]] = {
    "github_review_publications_total": frozenset(
        {"created", "superseded", "failed", "reconciled", "retry", "published"}
    ),
    "webhook_receipts_total": frozenset({"completed", "ignored", "failed", "retry"}),
    "ai_reviews_total": frozenset({"completed", "already_reviewed"}),
    "rag_index_runs_total": frozenset({"ok", "error"}),
    "rag_retrieval_total": frozenset(
        {
            "ok",
            "embedding_rate_limited",
            "embedding_transient_error",
            "embedding_error",
            "embedding_invalid",
            "unsupported_dialect",
        }
    ),
    "rag_review_context_total": frozenset({"available", "empty", "failed", "disabled"}),
    "embeddings_requests_total": frozenset(
        {
            "ok",
            "timeout",
            "network_error",
            "rate_limited",
            "permanent_error",
            "transient_error",
            "invalid_json",
            "invalid_response",
        }
    ),
    "langsmith_traces_total": frozenset(
        {"disabled", "started", "start_failed", "ok", "end_failed", "patch_failed", "child_failed"}
    ),
}


def _safe(metric: str, fn) -> None:
    """Run one metric update; never let instrumentation break a pipeline."""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - metrics must never raise
        logger.warning("metrics.record_failed", metric=metric, error_type=type(exc).__name__)


def _bounded_outcome(metric: str, outcome: str) -> str:
    allowed = _OUTCOMES.get(metric)
    if allowed is not None and outcome not in allowed:
        logger.warning("metrics.unexpected_outcome", metric=metric)
        return "other"
    return outcome


def record_github_review_publication(outcome: str) -> None:
    if _github_review_publications_total is None:
        return
    safe_outcome = _bounded_outcome("github_review_publications_total", outcome)
    _safe(
        "github_review_publications_total",
        lambda: _github_review_publications_total.labels(outcome=safe_outcome).inc(),
    )


def record_webhook_receipt(outcome: str) -> None:
    if _webhook_receipts_total is None:
        return
    safe_outcome = _bounded_outcome("webhook_receipts_total", outcome)
    _safe(
        "webhook_receipts_total",
        lambda: _webhook_receipts_total.labels(outcome=safe_outcome).inc(),
    )


def record_ai_review(outcome: str) -> None:
    if _ai_reviews_total is None:
        return
    safe_outcome = _bounded_outcome("ai_reviews_total", outcome)
    _safe(
        "ai_reviews_total",
        lambda: _ai_reviews_total.labels(outcome=safe_outcome).inc(),
    )


def record_rag_index_submitted() -> None:
    """Count one accepted index job (new row or requeued row)."""
    if _rag_index_jobs_submitted_total is None:
        return
    _safe(
        "rag_index_jobs_submitted_total",
        lambda: _rag_index_jobs_submitted_total.inc(),
    )


def record_rag_index_run(outcome: str, duration_seconds: float | None = None) -> None:
    if _rag_index_runs_total is None:
        return
    safe_outcome = _bounded_outcome("rag_index_runs_total", outcome)

    def update() -> None:
        _rag_index_runs_total.labels(outcome=safe_outcome).inc()
        if _rag_index_duration is not None and duration_seconds is not None:
            _rag_index_duration.observe(max(0.0, duration_seconds))

    _safe("rag_index_runs_total", update)


def record_rag_index_processed(*, files: int, chunks: int) -> None:
    """Count files and chunks written by one successful index run."""
    def update() -> None:
        if _rag_index_files_processed_total is not None:
            _rag_index_files_processed_total.inc(max(0, files))
        if _rag_index_chunks_processed_total is not None:
            _rag_index_chunks_processed_total.inc(max(0, chunks))

    _safe("rag_index_processed_total", update)


def record_rag_retrieval(
    outcome: str,
    duration_seconds: float | None = None,
    *,
    chunks: int | None = None,
    similarities: list[float] | None = None,
) -> None:
    """Count one retrieval attempt, its result size, and match quality."""
    if _rag_retrieval_total is None:
        return
    safe_outcome = _bounded_outcome("rag_retrieval_total", outcome)

    def update() -> None:
        _rag_retrieval_total.labels(outcome=safe_outcome).inc()
        if _rag_retrieval_duration is not None and duration_seconds is not None:
            _rag_retrieval_duration.observe(max(0.0, duration_seconds))
        if outcome != "ok":
            return
        if chunks is not None:
            if _rag_retrieval_chunks is not None:
                _rag_retrieval_chunks.observe(max(0, chunks))
            if chunks == 0 and _rag_retrieval_empty_total is not None:
                _rag_retrieval_empty_total.inc()
        if similarities and _rag_retrieval_similarity is not None:
            for value in similarities:
                _rag_retrieval_similarity.observe(max(0.0, min(1.0, float(value))))

    _safe("rag_retrieval_total", update)


def record_rag_review_context(
    outcome: str,
    *,
    chunks: int | None = None,
    duration_seconds: float | None = None,
) -> None:
    """Count how a review used repository context.

    outcome is one of: available, empty, failed, disabled. A failed retrieval
    does not fail the review (retrieval is fail-open), so it is counted here,
    not in the review failure path.
    """
    if _rag_review_context_total is None:
        return
    safe_outcome = _bounded_outcome("rag_review_context_total", outcome)

    def update() -> None:
        _rag_review_context_total.labels(outcome=safe_outcome).inc()
        if chunks is not None and _rag_review_chunks is not None:
            _rag_review_chunks.observe(max(0, chunks))
        if duration_seconds is not None and _rag_review_context_duration is not None:
            _rag_review_context_duration.observe(max(0.0, duration_seconds))

    _safe("rag_review_context_total", update)


def record_embedding_request(outcome: str) -> None:
    if _embeddings_requests_total is None:
        return
    safe_outcome = _bounded_outcome("embeddings_requests_total", outcome)
    _safe(
        "embeddings_requests_total",
        lambda: _embeddings_requests_total.labels(outcome=safe_outcome).inc(),
    )


def record_langsmith_trace(outcome: str) -> None:
    if _langsmith_traces_total is None:
        return
    safe_outcome = _bounded_outcome("langsmith_traces_total", outcome)
    _safe(
        "langsmith_traces_total",
        lambda: _langsmith_traces_total.labels(outcome=safe_outcome).inc(),
    )


def init_metrics() -> CollectorRegistry:
    """Create (once) and return the shared registry + metric objects."""
    global _http_requests_total, _http_duration, _database_up, _redis_up, _github_review_publications_total, _webhook_receipts_total, _ai_reviews_total  # noqa: PLW0603
    global _rag_index_runs_total, _rag_index_duration, _rag_retrieval_total, _rag_retrieval_duration, _embeddings_requests_total, _langsmith_traces_total  # noqa: PLW0603
    global _rag_index_jobs_submitted_total, _rag_index_files_processed_total, _rag_index_chunks_processed_total  # noqa: PLW0603
    global _rag_retrieval_chunks, _rag_retrieval_empty_total, _rag_retrieval_similarity  # noqa: PLW0603
    global _rag_review_context_total, _rag_review_chunks, _rag_review_context_duration  # noqa: PLW0603

    if _http_requests_total is None:
        _http_requests_total = Counter(
            "codescope_http_requests_total",
            "Total HTTP requests handled",
            labelnames=["method", "route", "status"],
            registry=REGISTRY,
        )
        _http_duration = Histogram(
            "codescope_http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=["method", "route", "status"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=REGISTRY,
        )
        _database_up = Gauge(
            "codescope_database_up",
            "PostgreSQL connectivity: 1 reachable, 0 unreachable",
            registry=REGISTRY,
        )
        _redis_up = Gauge(
            "codescope_redis_up",
            "Redis connectivity: 1 reachable, 0 unreachable",
            registry=REGISTRY,
        )
        _github_review_publications_total = Counter(
            "codescope_github_review_publications_total",
            "GitHub review publishing outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _webhook_receipts_total = Counter(
            "codescope_webhook_receipts_total",
            "Webhook receipt processing outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _ai_reviews_total = Counter(
            "codescope_ai_reviews_total",
            "AI review outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _rag_index_runs_total = Counter(
            "codescope_rag_index_runs_total",
            "Repository indexing runs by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _rag_index_duration = Histogram(
            "codescope_rag_index_duration_seconds",
            "Repository indexing duration in seconds",
            buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0),
            registry=REGISTRY,
        )
        _rag_retrieval_total = Counter(
            "codescope_rag_retrieval_total",
            "RAG retrieval outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _rag_retrieval_duration = Histogram(
            "codescope_rag_retrieval_duration_seconds",
            "RAG retrieval duration in seconds",
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
            registry=REGISTRY,
        )
        _embeddings_requests_total = Counter(
            "codescope_embeddings_requests_total",
            "Embedding provider request outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _langsmith_traces_total = Counter(
            "codescope_langsmith_traces_total",
            "LangSmith trace outcomes by bounded outcome label",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _rag_index_jobs_submitted_total = Counter(
            "codescope_rag_index_jobs_submitted_total",
            "Repository index jobs submitted to the queue",
            registry=REGISTRY,
        )
        _rag_index_files_processed_total = Counter(
            "codescope_rag_index_files_processed_total",
            "Repository files written by successful index runs",
            registry=REGISTRY,
        )
        _rag_index_chunks_processed_total = Counter(
            "codescope_rag_index_chunks_processed_total",
            "Code chunks written by successful index runs",
            registry=REGISTRY,
        )
        _rag_retrieval_chunks = Histogram(
            "codescope_rag_retrieval_chunks",
            "Number of code chunks returned per retrieval",
            buckets=(0.0, 1.0, 2.0, 4.0, 8.0, 12.0, 16.0, 24.0, 32.0, 50.0),
            registry=REGISTRY,
        )
        _rag_retrieval_empty_total = Counter(
            "codescope_rag_retrieval_empty_total",
            "Retrievals that returned no chunks above the similarity threshold",
            registry=REGISTRY,
        )
        _rag_retrieval_similarity = Histogram(
            "codescope_rag_retrieval_similarity",
            "Cosine similarity of retrieved code chunks (0..1)",
            buckets=(0.0, 0.25, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0),
            registry=REGISTRY,
        )
        _rag_review_context_total = Counter(
            "codescope_rag_review_context_total",
            "AI reviews by repository-context outcome",
            labelnames=["outcome"],
            registry=REGISTRY,
        )
        _rag_review_chunks = Histogram(
            "codescope_rag_review_chunks",
            "Code chunks injected into one review prompt",
            buckets=(0.0, 1.0, 2.0, 4.0, 8.0, 12.0, 16.0, 24.0, 32.0, 50.0),
            registry=REGISTRY,
        )
        _rag_review_context_duration = Histogram(
            "codescope_rag_review_context_duration_seconds",
            "Time to retrieve repository context for a review",
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=REGISTRY,
        )
        logger.info("metrics.initialised")
    return REGISTRY


def record_http_request(method: str, route: str, status_code: int, duration_seconds: float) -> None:
    """Record one completed HTTP request. Safe no-op before init_metrics()."""
    if _http_requests_total is None or _http_duration is None:
        return
    labels = {"method": method, "route": route, "status": str(status_code)}

    def update() -> None:
        _http_requests_total.labels(**labels).inc()
        _http_duration.labels(**labels).observe(max(duration_seconds, 0.0))

    _safe("http_requests_total", update)


def set_database_up(up: bool) -> None:
    if _database_up is None:
        return
    _safe("database_up", lambda: _database_up.set(1 if up else 0))


def set_redis_up(up: bool) -> None:
    if _redis_up is None:
        return
    _safe("redis_up", lambda: _redis_up.set(1 if up else 0))


def render_metrics() -> bytes:
    """Render the registry in Prometheus text format."""
    from prometheus_client import generate_latest

    init_metrics()
    return generate_latest(REGISTRY)
