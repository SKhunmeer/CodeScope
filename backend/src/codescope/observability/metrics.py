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

Future milestones plug into the same registry (see docs/observability.md):
- codescope_job_queue_latency_seconds, codescope_worker_duration_seconds
- codescope_indexing_duration_seconds
- codescope_rag_retrieval_latency_seconds, codescope_embedding_duration_seconds
  (LLM-side meters live with the LLM layer when it lands; LangSmith is
   deliberately deferred to that milestone, not mixed in here.)
- codescope_llm_request_latency_seconds, codescope_llm_tokens_total,
  codescope_llm_cost_per_review (histogram)
- codescope_cache_hit_total / codescope_cache_miss_total
- codescope_pr_review_duration_seconds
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


def record_github_review_publication(outcome: str) -> None:
    if _github_review_publications_total is None:
        return
    _github_review_publications_total.labels(outcome=outcome).inc()


def record_webhook_receipt(outcome: str) -> None:
    if _webhook_receipts_total is None:
        return
    _webhook_receipts_total.labels(outcome=outcome).inc()


def record_ai_review(outcome: str) -> None:
    if _ai_reviews_total is None:
        return
    _ai_reviews_total.labels(outcome=outcome).inc()


def record_rag_index_run(outcome: str, duration_seconds: float | None = None) -> None:
    if _rag_index_runs_total is None:
        return
    _rag_index_runs_total.labels(outcome=outcome).inc()
    if _rag_index_duration is not None and duration_seconds is not None:
        _rag_index_duration.observe(max(0.0, duration_seconds))


def record_rag_retrieval(outcome: str, duration_seconds: float | None = None) -> None:
    if _rag_retrieval_total is None:
        return
    _rag_retrieval_total.labels(outcome=outcome).inc()
    if _rag_retrieval_duration is not None and duration_seconds is not None:
        _rag_retrieval_duration.observe(max(0.0, duration_seconds))


def record_embedding_request(outcome: str) -> None:
    if _embeddings_requests_total is None:
        return
    _embeddings_requests_total.labels(outcome=outcome).inc()


def record_langsmith_trace(outcome: str) -> None:
    if _langsmith_traces_total is None:
        return
    _langsmith_traces_total.labels(outcome=outcome).inc()


def init_metrics() -> CollectorRegistry:
    """Create (once) and return the shared registry + metric objects."""
    global _http_requests_total, _http_duration, _database_up, _redis_up, _github_review_publications_total, _webhook_receipts_total, _ai_reviews_total  # noqa: PLW0603
    global _rag_index_runs_total, _rag_index_duration, _rag_retrieval_total, _rag_retrieval_duration, _embeddings_requests_total, _langsmith_traces_total  # noqa: PLW0603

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
        logger.info("metrics.initialised")
    return REGISTRY


def record_http_request(method: str, route: str, status_code: int, duration_seconds: float) -> None:
    """Record one completed HTTP request. Safe no-op before init_metrics()."""
    if _http_requests_total is None or _http_duration is None:
        return
    labels = {"method": method, "route": route, "status": str(status_code)}
    _http_requests_total.labels(**labels).inc()
    _http_duration.labels(**labels).observe(max(duration_seconds, 0.0))


def set_database_up(up: bool) -> None:
    if _database_up is not None:
        _database_up.set(1 if up else 0)


def set_redis_up(up: bool) -> None:
    if _redis_up is not None:
        _redis_up.set(1 if up else 0)


def render_metrics() -> bytes:
    """Render the registry in Prometheus text format."""
    from prometheus_client import generate_latest

    init_metrics()
    return generate_latest(REGISTRY)
