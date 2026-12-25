# CodeScope Performance Benchmarks & RAG Evaluation (Task 13)

This document reports **actual measured results** from the reproducible benchmark
harness in `backend/benchmarks/`. Raw JSON reports for the run described here are
committed in `backend/benchmarks/results/`.

> **Scope and honesty note:** No performance targets or SLAs are claimed or
> implied. All numbers below are measurements of one local run on the environment
> documented below. Paid external APIs (GitHub, embedding provider, LLM provider)
> were **not** called: no provider credentials are configured locally, so those
> boundaries use deterministic offline test doubles. Consequently these figures
> characterise CodeScope's application, database, pgvector, and worker machinery
> — **not** live GitHub/embedding/LLM latency or live semantic retrieval quality.

## 1. Environment and methodology

| Item | Measured value / setting |
| --- | --- |
| Recorded at (UTC) | `2026-12-25T15:31:31.185857+00:00` |
| Platform | `macOS-26.5.2-arm64-arm-64bit`, `arm64`, 8 CPUs |
| Python | `3.12.16` |
| Database | `PostgreSQL 17.12` (`pgvector`) at `localhost:5433` |
| Redis | `7.4.12` at `localhost:6380` |
| External APIs | None — deterministic offline doubles for GitHub, embeddings, LLM |
| Benchmark isolation | Dedicated database `codescope_benchmark`; each scenario resets its own PostgreSQL schema (`benchmark`) so application/test tables are never touched |
| Timing | `time.perf_counter()` wall time; nearest-rank percentiles (p50/p95/p99); warmups excluded |
| Tooling location | `backend/benchmarks/` — never imported by `src/codescope` |

Reproduce the full suite from `backend/` with:

```bash
PYTHONPATH=src:. .venv/bin/python -m benchmarks.run_all \
  --database-url postgresql+asyncpg://codescope:changeme@localhost:5433/codescope_benchmark \
  --redis-url redis://localhost:6380/0
```

The command writes `api.json`, `rag.json`, `indexing.json`, `reviews.json`,
`workers.json`, and `summary.json` into `backend/benchmarks/results/`.
Individual scripts (`benchmarks.bench_api`, `bench_rag`, `bench_indexing`,
`bench_reviews`, `bench_workers`) can also be run with `--help` to view their
parameters.

### What is real vs. double

- **Real:** FastAPI `create_app` + lifespan + middleware, SQLAlchemy/asyncpg
  queries and commits, PostgreSQL/pgvector `cosine_distance` search, Redis
  connectivity checks, Alembic-compatible schema, `RetrievalService`,
  `RepositoryIndexService`, `PullRequestReviewService`, `WebhookDispatcher`,
  `WebhookWorker` claim/lease/retry transitions, prompt construction, structured
  output validation, and review/finding persistence.
- **Double:** GitHub REST responses and webhook fixtures (in-memory), 1536-dim
  hashed bag-of-words embeddings (`benchmark-hash-v1`), and structured review
  JSON output (`benchmark-review-v1`). These doubles are deterministic and
  require no network or API keys.

## 2. API latency (p50, p95, p99)

**Method:** Real ASGI app driven in-process with `httpx.ASGITransport`, real
PostgreSQL and Redis, 3 warmup requests per endpoint, 60 measured requests per
endpoint (300 total) with concurrency 8 via an asyncio semaphore. Rate limiting
and OTLP export disabled. Client-observed wall time in ms.

| Endpoint | p50 | p95 | p99 | Errors |
| --- | ---: | ---: | ---: | ---: |
| `GET /health` | 0.146 | 0.180 | 0.201 | 0 |
| `GET /health/ready` (PostgreSQL + Redis check) | 5.666 | 15.469 | 17.318 | 0 |
| `GET /metrics` | 0.730 | 0.790 | 0.828 | 0 |
| `GET /api/v1/auth/me` (session + DB) | 6.248 | 8.125 | 9.401 | 0 |
| `GET /api/v1/organizations/{org_id}/overview` (auth + 6 count queries) | 14.227 | 18.441 | 20.529 | 0 |
| **Pooled across all 300 requests** | **5.575** | **14.762** | **18.441** | **0** |

Source: `backend/benchmarks/results/api.json`.

## 3. RAG retrieval latency and evaluation

**Dataset:** `backend/benchmarks/data/rag_eval_dataset.json` —
`codescope-rag-eval-v1`, a fixed synthetic corpus of **39 chunks** across 13
topics and **12 graded queries** with **33 relevant (query, chunk) pairs**.
Labels are verified on load (no duplicate ids, no unknown relevance ids).

**Method:** All 39 chunks are embedded with the deterministic offline embedder
and inserted into real `code_chunks` rows (`vector(1536)`). Each query is run
through the real `RetrievalService.retrieve` on PostgreSQL/pgvector, repeated
5 times per query (60 evaluation calls), after 2 warmup queries. Evaluation runs
with `top_k=5`, `min_similarity=0.0`, and a large context budget to isolate
ranking quality. Latency is also reported for the default production retrieval
settings (`top_k=8`, `min_similarity=0.25`, `max_context_chars=12000`), 60 calls.

**Metrics:** Macro-averaged over the 12 queries; Recall@5 = fraction of a
query's relevant chunks found in the top 5; Precision@5 = fraction of the top 5
that are relevant; MRR@5 = reciprocal rank of the first relevant hit.

| Metric | Measured |
| --- | ---: |
| Recall@5 | 1.0000 |
| Precision@5 | 0.5500 |
| MRR@5 | 1.0000 |

| Retrieval configuration | p50 | p95 | p99 | Calls |
| --- | ---: | ---: | ---: | ---: |
| Evaluation config (`top_k=5`, `min_similarity=0.0`) | 1.153 | 1.319 | 1.989 | 60 |
| Default config (`top_k=8`, `min_similarity=0.25`) | 0.869 | 0.980 | 1.206 | 60 |

Because the corpus has 2–3 relevant chunks per query, the theoretical maximum
Precision@5 on this dataset is `33 / (12 × 5) = 0.55`, which is what was
measured. These scores validate the retrieval wiring and pgvector filtering on a
small reproducible dataset; they do **not** measure production semantic
embedding quality, which requires a real embedding provider and a larger,
human-labelled corpus.

Source: `backend/benchmarks/results/rag.json`.

## 4. Indexing throughput

**Method:** Real `RepositoryIndexService.index_repository` with real PostgreSQL
chunk inserts and pgvector writes, fed by deterministic in-memory GitHub
tree/blob fixtures (one source-like file with 1 chunk per file, 60 files per
run) and the offline embedder. 3 full runs, each in a fresh tenant/schema plus
one incremental no-op run on unchanged tree SHAs. Wall time includes service
execution and session commit.

| Metric | Measured |
| --- | ---: |
| Total full runs | 3 |
| Total files indexed / chunks written | 180 / 180 |
| Total wall time | 0.132 s |
| Aggregate files per second | 1368.02 |
| Aggregate chunks per second | 1368.02 |
| Per-run wall times | 54.790, 38.663, 38.124 ms |
| Incremental no-op (60 unchanged files) | 4.463 ms, 0 chunks written |

Source: `backend/benchmarks/results/indexing.json`.

## 5. End-to-end PR review processing time

**Method:** Real `PullRequestReviewService.review_pull_request` on 12 distinct
seeded PRs (6 changed files each, 20 seeded RAG context chunks), including PR
file loading, pgvector context retrieval, prompt construction, deterministic
provider call, structured-output validation, review + finding inserts, and
session commit. Sequential, concurrency 1. Provider/embedder phase timings are
offline double timings.

| Metric | p50 | p95 | p99 | Count |
| --- | ---: | ---: | ---: | ---: |
| End-to-end review (ms) | 4.330 | 9.487 | 9.487 | 12 |
| Provider phase, offline double (ms) | 0.012 | 0.066 | 0.066 | 12 |
| Embedding phase, offline double (ms) | 0.088 | 0.101 | 0.101 | 12 |

All 12 reviews completed and persisted 12 valid `ReviewFinding` rows.

Source: `backend/benchmarks/results/reviews.json`.

## 6. Concurrent review-job handling and background-job success rate

**Method:** Real `GitHubWebhookReceipt` rows in PostgreSQL are claimed by the
real `WebhookWorker.run_once` loop (`FOR UPDATE SKIP LOCKED`, lease stamps,
bounded `WorkerConfig.concurrency = 5`, batch size 10, `max_attempts = 3`,
retry delay 0.01 s), dispatched by the real `WebhookDispatcher` through PR
ingestion, RAG retrieval, and review persistence. 24 jobs per scenario.
Two scenarios:

1. **Steady state:** no injected failures.
2. **Retry recovery:** 5 of 24 deliveries (≈20%) receive one injected
   `GitHubTransientError` on their first attempt and recover via the worker's
   real retry/backoff path.

| Scenario | Jobs | Concurrency | Completed | Success rate | Mean attempts | Jobs/s | Batch p50 / p95 / p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Steady state | 24 | 5 | 24 | 1.0000 | 1.000 | 211.43 | 35.046 / 59.118 / 59.118 |
| Retry recovery (5 injected failures) | 24 | 5 | 24 | 1.0000 | 1.208 | 133.74 | 34.629 / 64.056 / 64.056 |

Completed job duration (receipt `created_at` → `completed_at`, includes polling
and retry delay): steady state p50/p95/p99 = 81.977 / 114.034 / 114.253 ms;
retry recovery = 87.659 / 179.851 / 180.158 ms. No receipts were left in
`failed`, `ignored`, or `retry` state at the end of either scenario.

Source: `backend/benchmarks/results/workers.json`.

## 7. Interpretation and limitations

- Latency numbers are dominated by local PostgreSQL/pgvector work and Python
  orchestration; in production, network GitHub calls, embedding API calls, and
  LLM generation will dominate end-to-end latency and worker throughput.
- Retrieval quality numbers are bounded by the synthetic dataset size (39
  chunks, 12 queries) and the offline lexical embedder. They are a regression
  check for tenant-scoped pgvector retrieval, not a claim about production RAG
  relevance.
- All results are hardware-, OS-, and database-state-dependent. Re-run the
  suite to obtain a fresh measurement before using any number for capacity
  planning.
- Benchmark code lives outside `src/codescope`, is excluded from production
  imports (verified by unit test), and only ever writes to a database whose
  name contains `bench` or `test`.
