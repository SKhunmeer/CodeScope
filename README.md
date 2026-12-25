# CodeScope

**AI-powered, multi-tenant GitHub pull request review platform.**

CodeScope connects to GitHub repositories as a GitHub App, indexes source code
into PostgreSQL with pgvector, and runs retrieval-augmented AI reviews in
durable background workers. Findings are stored per organization and, when
enabled, published back to GitHub as pull request reviews. A Next.js dashboard
gives each organization a scoped view of installations, repositories, pull
requests, reviews, and publication history.

Teams get automated PR feedback, but most review bots only see the diff.
CodeScope adds repository context through semantic code retrieval while keeping
strict tenant isolation, durable webhook processing, and observable
background work.

[![CI](https://github.com/Skhunmeer/CodeScope/actions/workflows/ci.yml/badge.svg)](https://github.com/Skhunmeer/CodeScope/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![Next.js 14](https://img.shields.io/badge/Next.js-14-000000?logo=nextdotjs&logoColor=white)
![PostgreSQL 17 + pgvector](https://img.shields.io/badge/PostgreSQL-17%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)
![Redis 7](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)

## Key capabilities

- **GitHub App integration and webhook processing.** App JWT signing,
  installation token minting with caching, installation association with
  ownership proof, repository sync, HMAC-SHA256 webhook verification, durable
  idempotent webhook receipts, and installation/repository/pull request event
  dispatch.
- **Multi-tenant authentication and isolation.** scrypt password hashing,
  HMAC-signed session cookies, CSRF double-submit protection, role checks
  (OWNER/ADMIN for management actions), and organization-scoped queries
  backed by composite foreign keys.
- **Repository indexing and code-aware RAG.** Language-aware file filtering,
  chunking with overlap, batched embeddings, incremental re-indexing by
  blob/content hash, stale chunk deletion, and pgvector cosine retrieval
  scoped by organization and repository.
- **AI-powered PR review and GitHub feedback.** Provider adapters for
  OpenAI-compatible and Anthropic chat APIs, prompt-injection-resistant
  prompts, structured output validation, duplicate-review protection by
  `(pull request, head SHA, prompt version)`, and optional review publishing
  with intent rows and lease-based reconciliation.
- **Redis-backed background processing.** Separate webhook and index worker
  processes, database-backed claims with leases and retry/backoff, and
  Redis-backed fixed-window rate limits on sensitive API endpoints.
- **Observability, metrics, and tracing.** Structured JSON logging with
  correlation IDs, OpenTelemetry instrumentation for HTTP/database/Redis,
  Prometheus metrics at `/metrics`, and optional LangSmith tracing for the
  AI/RAG review workflow.
- **Performance benchmarking and RAG evaluation.** Standalone benchmark
  harness, reproducible RAG evaluation dataset, and committed raw results in
  `backend/benchmarks/results/`.

## Architecture

```mermaid
flowchart LR
    subgraph Client
        FE["Next.js dashboard"]
        GH["GitHub App<br/>webhooks + REST API"]
    end

    subgraph CodeScope["CodeScope"]
        API["FastAPI API<br/>auth, dashboard, webhooks"]
        WW["Webhook worker<br/>codescope-webhook-worker"]
        IW["Index worker<br/>codescope-index-worker"]
        DB[("PostgreSQL 17<br/>+ pgvector")]
        RD[("Redis 7")]
    end

    subgraph External["External providers (optional)"]
        EMB["Embedding API"]
        LLM["LLM provider"]
        LS["LangSmith"]
    end

    FE -->|"HTTPS + session cookie"| API
    GH -->|"POST /webhooks/github<br/>HMAC signed"| API
    API -->|"store receipts, claims,<br/>dashboard queries"| DB
    API -->|"rate limits, readiness"| RD
    API -->|"enqueue index requests"| DB
    API -->|"App token, repo metadata"| GH

    WW -->|"claim receipts<br/>with leases"| DB
    WW -->|"PR files, publish reviews"| GH
    WW -->|"RAG query embeddings"| EMB
    WW -->|"structured review"| LLM
    WW -.->|"optional traces"| LS

    IW -->|"claim index requests"| DB
    IW -->|"fetch tree and blobs"| GH
    IW -->|"embed code chunks"| EMB
    IW -->|"write vectors"| DB
```

### Request and review flow

1. **Webhook intake.** GitHub sends a signed delivery to
   `POST /webhooks/github`. The API verifies the signature and stores a
   receipt row in PostgreSQL, then returns `202`. The API process never runs
   reviews.
2. **Background processing.** `codescope-webhook-worker` claims pending
   receipts with `FOR UPDATE SKIP LOCKED` and a lease, dispatches the event,
   and records retries with exponential backoff for transient failures.
3. **PR ingestion.** Pull request events persist PR metadata and changed
   files. Repository and installation events reconcile GitHub state.
4. **Repository indexing.** When `RAG_ENABLED=true`, repository sync and
   default-branch pushes enqueue index rows. `codescope-index-worker` fetches
   the Git tree and blobs, chunks and embeds the code, and stores
   `vector(1536)` chunks in `code_chunks`.
5. **AI review.** The webhook worker builds a bounded diff prompt, optionally
   retrieves repository context through pgvector, calls the configured LLM
   provider, validates structured output, and stores review and finding rows.
6. **Publishing.** When `GITHUB_REVIEW_PUBLISHING_ENABLED=true`, a publication
   intent row is created and the worker publishes the review to GitHub with
   lease-based claims and reconciliation.
7. **Dashboard.** The frontend calls the authenticated dashboard API with the
   organization session cookie and displays repositories, pull requests,
   reviews, retrieved RAG sources, and publication history.

## Technology stack

| Area | Technologies |
| --- | --- |
| Frontend | Next.js 14 (App Router), React 18, TypeScript 5, Tailwind CSS 3, TanStack Query 5 |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic v2, pydantic-settings, SQLAlchemy 2 (async), asyncpg, Alembic |
| Database | PostgreSQL 17 with pgvector, Redis 7 |
| AI / RAG | OpenAI-compatible chat and embeddings endpoints, Anthropic adapter, pgvector cosine retrieval, LangSmith tracing (optional) |
| Infrastructure | Docker, Docker Compose, uv, GitHub Actions CI |
| Observability | structlog JSON logging, OpenTelemetry, Prometheus client |
| Testing | pytest, pytest-asyncio, aiosqlite, httpx, Vitest, Testing Library |

## Project structure

```text
CodeScope/
├── .github/
│   └── workflows/
│       └── ci.yml                  # Backend tests/migrations + frontend checks/build
├── .env.example                    # Environment template (no real secrets)
├── compose.yaml                    # PostgreSQL, Redis, API, workers, frontend
├── docs/                           # Audits, webhook/GitHub/observability/benchmark docs
├── README.md
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml              # Backend dependencies, pytest/coverage config
│   ├── uv.lock
│   ├── alembic.ini
│   ├── migrations/
│   │   ├── env.py
│   │   ├── script.py.mako
│   │   └── versions/               # Alembic chain ending at d4e5f6a7b8c9 (RAG tables)
│   ├── scripts/
│   │   └── seed_demo_data.py       # Labelled local demo fixture
│   ├── src/codescope/
│   │   ├── __main__.py             # API entry point (codescope command)
│   │   ├── config.py               # Settings, production guards, secret redaction
│   │   ├── webhook_worker.py       # Webhook worker entry point
│   │   ├── index_worker.py         # Index worker entry point
│   │   ├── api/
│   │   │   ├── app.py              # App factory, lifespan, router wiring
│   │   │   ├── middleware.py       # Request IDs, body cap, security headers, logging
│   │   │   ├── errors.py           # Unified JSON error envelope
│   │   │   ├── rate_limit.py       # Rate-limit wiring
│   │   │   └── v1/
│   │   │       ├── auth.py         # Register, login, logout, me, CSRF
│   │   │       ├── dashboard.py    # Org overview, installations, repos, PRs, reviews, index
│   │   │       ├── health.py       # /health and /health/ready
│   │   │       └── webhooks.py     # POST /webhooks/github
│   │   ├── auth/                   # Permission model and tenant context
│   │   ├── ai/
│   │   │   ├── providers.py        # OpenAI-compatible and Anthropic adapters
│   │   │   ├── prompts.py          # Bounded prompts with untrusted data blocks
│   │   │   ├── validation.py       # Structured review-output validation
│   │   │   └── embeddings.py       # Batched embeddings client and dimension checks
│   │   ├── rag/
│   │   │   ├── chunking.py         # File filtering and overlap-aware chunking
│   │   │   └── retrieval.py        # Tenant-scoped pgvector cosine retrieval
│   │   ├── services/
│   │   │   ├── dashboard_auth.py
│   │   │   ├── github_installations.py
│   │   │   ├── github_repo_sync.py
│   │   │   ├── github_review_publishing.py
│   │   │   ├── pull_request_files.py
│   │   │   ├── pull_request_reviews.py
│   │   │   ├── pull_request_webhooks.py
│   │   │   ├── repository_index_queue.py
│   │   │   ├── repository_index_worker.py
│   │   │   ├── repository_indexing.py
│   │   │   ├── rate_limiting.py
│   │   │   ├── webhook_dispatcher.py
│   │   │   ├── webhook_receipt_store.py
│   │   │   └── webhook_worker.py
│   │   ├── integrations/
│   │   │   ├── github/             # REST client and webhook signature verification
│   │   │   └── github_app/         # App JWT, token exchange/cache, errors
│   │   ├── infrastructure/
│   │   │   ├── database/
│   │   │   │   ├── engine.py       # Async engine/session factory
│   │   │   │   └── models/         # SQLAlchemy tenant, GitHub, PR, review, RAG models
│   │   │   └── redis.py
│   │   └── observability/
│   │       ├── logging.py          # structlog JSON/console logging
│   │       ├── tracing.py          # OpenTelemetry setup
│   │       ├── metrics.py          # Prometheus registry and bounded-label metrics
│   │       └── langsmith_tracing.py
│   ├── tests/
│   │   ├── conftest.py
│   │   ├── fixtures/
│   │   ├── unit/                   # Auth, AI, RAG, webhooks, services, benchmarks
│   │   └── integration/            # PostgreSQL/pgvector and Redis tests
│   └── benchmarks/
│       ├── run_all.py              # Runs the full benchmark suite
│       ├── bench_api.py            # Endpoint latency p50/p95/p99
│       ├── bench_rag.py            # Retrieval latency + Recall/Precision/MRR@5
│       ├── bench_indexing.py       # Indexing throughput
│       ├── bench_reviews.py        # End-to-end PR review timing
│       ├── bench_workers.py        # Concurrent jobs and worker success rate
│       ├── common.py               # Timing, environment, offline test doubles
│       ├── dataset.py              # RAG evaluation dataset loader/validator
│       ├── data/
│       │   └── rag_eval_dataset.json
│       └── results/                # Committed raw JSON benchmark results
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── package-lock.json
    ├── next.config.mjs             # Security headers and CSP wiring
    ├── security-headers.mjs
    ├── tailwind.config.ts
    ├── tsconfig.json
    ├── vitest.config.ts
    ├── .env.local.example          # NEXT_PUBLIC_API_BASE_URL template
    ├── scripts/
    │   └── screenshots.mjs         # Local screenshot capture helper
    ├── screenshots/                # Captured local UI screenshots
    ├── src/
    │   ├── app/
    │   │   ├── page.tsx            # Landing page
    │   │   ├── login/, register/
    │   │   └── app/
    │   │       ├── page.tsx        # Dashboard overview
    │   │       ├── activity/, analytics/, history/
    │   │       ├── repositories/   # Repo list and per-repo PRs
    │   │       ├── pull-requests/  # PR list and detail
    │   │       ├── reviews/        # Review list and detail
    │   │       └── settings/       # GitHub connect/sync and RAG index controls
    │   ├── components/             # App shell, protected route, UI kit, icons
    │   ├── features/               # Finding, PR row, publication components
    │   └── lib/                    # Typed API client, auth context, shared types
    └── tests/                      # API client, components, security-header tests
```

### Directory responsibilities

- **`backend/src/codescope/api/`** — HTTP layer only: routing, middleware,
  request validation, error envelopes, and health/metrics endpoints.
- **`backend/src/codescope/services/`** — business workflows: auth, GitHub
  installations and sync, webhook dispatch and workers, PR review
  orchestration, GitHub publishing, and RAG indexing.
- **`backend/src/codescope/ai/` and `rag/`** — provider adapters, prompt
  construction, output validation, embeddings, chunking, and retrieval.
- **`backend/src/codescope/infrastructure/`** — database engine, SQLAlchemy
  models, Redis client, and migrations.
- **`backend/src/codescope/integrations/`** — GitHub REST client, webhook
  signature verification, GitHub App JWT and installation tokens.
- **`backend/src/codescope/observability/`** — logging, tracing, metrics, and
  optional LangSmith integration.
- **`backend/migrations/`** — Alembic revision chain; must stay at a single
  head.
- **`backend/tests/`** — unit tests (SQLite-compatible) and integration tests
  that need PostgreSQL with pgvector and Redis.
- **`backend/benchmarks/`** — isolated benchmark and evaluation tooling. It
  is never imported by `src/codescope`.
- **`frontend/src/`** — Next.js App Router pages, shared components, and the
  typed API client. Authentication state stays in the backend session cookie.
- **`.github/workflows/ci.yml`** — CI for backend tests, migrations, and
  frontend checks/build.
- **`docs/`** — audit reports, webhook/GitHub behavior, observability notes,
  and benchmark methodology/results.

## Getting started

### Prerequisites

- Docker with Compose v2 (for PostgreSQL, Redis, and optional containerized
  API/workers/frontend)
- Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.13.6 for local backend
  development (CI uses `setup-uv` with this version)
- Node.js 22 for local frontend development and CI-equivalent checks
- PostgreSQL 17 with pgvector and Redis 7 if you run services without Docker

### Clone and configure

```bash
git clone https://github.com/Skhunmeer/CodeScope.git
cd CodeScope
cp .env.example .env
```

Set at least `DASHBOARD_SESSION_SECRET` to a long random value in `.env`.
The template defaults use Compose service names (`postgres`, `redis`). For
host-based runs, change them to `localhost` with ports `5433` and `6380`.

Never commit `.env`, private keys, or API keys.

### Docker Compose startup

```bash
docker compose up -d postgres redis
cd backend && uv sync --extra dev && uv run alembic upgrade head && cd ..
docker compose up -d api frontend
```

- Dashboard: `http://localhost:3000`
- API liveness: `http://localhost:8000/health`
- API readiness (PostgreSQL, pgvector, Redis): `http://localhost:8000/health/ready`

Start background workers when you need webhook processing, AI review,
publishing, or RAG indexing:

```bash
docker compose --profile worker up -d worker
docker compose --profile index-worker up -d index-worker
```

Register at `http://localhost:3000/register`. Registration creates a personal
organization with the new user as OWNER. Then install the CodeScope GitHub App,
connect its numeric installation ID in **Settings**, and sync repositories.

### Local development without containerized API/frontend

```bash
docker compose up -d postgres redis

cd backend
uv sync --extra dev
export DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
export REDIS_URL="redis://localhost:6380/0"
export DASHBOARD_SESSION_SECRET="replace-with-a-long-random-value"
uv run alembic upgrade head
uv run uvicorn codescope.api.app:app --reload --port 8000
```

In separate terminals:

```bash
cd backend
export DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
export REDIS_URL="redis://localhost:6380/0"
export WEBHOOK_WORKER_ENABLED=true
uv run codescope-webhook-worker

# Optional, when RAG is enabled
uv run codescope-index-worker
```

Frontend:

```bash
cd frontend
cp .env.local.example .env.local
npm ci
npm run dev
```

### Database migrations

Run migrations from `backend/` with `DATABASE_URL` pointing at your database:

```bash
uv run alembic upgrade head
```

Check the migration chain:

```bash
uv run alembic heads
uv run alembic check
```

Migrations are not applied automatically when a container starts. Run
`alembic upgrade head` against a new database before starting the API.

## Configuration

The full annotated template is [`.env.example`](.env.example). Only variable
names are documented here; never place real secrets in tracked files.

### Required core settings

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Async PostgreSQL URL using `postgresql+asyncpg://` |
| `REDIS_URL` | Redis URL for rate limits and readiness checks |
| `DASHBOARD_SESSION_SECRET` | Signs dashboard session cookies; login fails closed when unset. Required in production |
| `TRUSTED_HOSTS` | Comma-separated Host names accepted by the API. Required in production; `*` is rejected |
| `CORS_ALLOW_ORIGINS` | Browser origins allowed with credentials. Production rejects `*` and localhost |
| `NEXT_PUBLIC_API_BASE_URL` | Frontend-visible API base URL (default `http://localhost:8000`). Baked in at frontend image build time |

Production additionally requires placeholder passwords to be replaced and
enforces `DEBUG=false`, `DATABASE_ECHO=false`, `LOG_FORMAT=json`,
`DASHBOARD_SESSION_SECRET`, `TRUSTED_HOSTS`, and real CORS origins.

### GitHub App setup

Configure a GitHub App and install it on the account or organization:

- Set the webhook URL to `https://<api-host>/webhooks/github`.
- Set a webhook secret and use the same value for `GITHUB_WEBHOOK_SECRET`.
- Enable permissions needed for repository metadata, pull request read/write
  (publishing), and contents read (indexing).
- Subscribe to `installation`, `installation_repositories`, `pull_request`,
  and (for RAG) `push` events.
- Set `GITHUB_APP_ID` and `GITHUB_APP_PRIVATE_KEY` (PEM; use `\n` escapes on
  one line or a quoted multiline value).
- After starting the API, connect the installation by numeric ID in Settings.
  The backend proves ownership by minting an installation token and checking
  the installation identity.

See [`docs/github-app-authentication.md`](docs/github-app-authentication.md),
[`docs/github-installation-sync.md`](docs/github-installation-sync.md), and
[`docs/github-webhooks.md`](docs/github-webhooks.md).

### AI review configuration

AI review is **disabled by default** (`AI_REVIEW_ENABLED=false`,
`AI_PROVIDER=none`). To enable it in the webhook worker:

```text
AI_REVIEW_ENABLED=true
AI_PROVIDER=openai          # openai or anthropic
AI_MODEL=<model name>
AI_API_KEY=<secret>
```

Optional settings include `AI_API_BASE_URL`, `AI_TIMEOUT_SECONDS`,
`AI_MAX_RETRIES`, `AI_MAX_DIFF_CHARS`, `AI_MAX_FILES_PER_REVIEW`, and
`AI_MAX_PATCH_CHARS_PER_FILE`. Reviews run only in the worker process.

### RAG configuration

Repository indexing and retrieval are **disabled by default**
(`RAG_ENABLED=false`). When enabled, set an OpenAI-compatible embeddings
endpoint:

```text
RAG_ENABLED=true
AI_EMBEDDING_MODEL=<embedding model, e.g. text-embedding-3-small>
AI_EMBEDDING_API_KEY=<secret, or fall back to AI_API_KEY>
```

`AI_EMBEDDING_DIMENSIONS` must stay `1536` because `code_chunks.embedding` is
`vector(1536)`. Tuning variables include `RAG_TOP_K` (default 8),
`RAG_MIN_SIMILARITY` (default 0.25), `RAG_MAX_CONTEXT_CHARS` (default 12000),
chunk size/overlap, file limits, and `RAG_INDEX_MAX_ATTEMPTS`. The API only
enqueues index work; run `codescope-index-worker` (Compose profile
`index-worker`) to process it.

### GitHub review publishing

Publishing is **disabled by default** (`GITHUB_REVIEW_PUBLISHING_ENABLED=false`).
Enable it only when the GitHub App has pull request write permission and an
AI provider is configured. Limits: `GITHUB_REVIEW_MAX_COMMENTS_PER_REVIEW`
(default 100) and `GITHUB_REVIEW_MAX_SUMMARY_CHARS` (default 60000).

### LangSmith tracing (optional)

LangSmith tracing is **disabled by default** (`LANGSMITH_TRACING=false`).
When enabled, set `LANGSMITH_API_KEY`; `LANGSMITH_PROJECT` defaults to
`codescope`, and `LANGSMITH_ENDPOINT` is optional. Traces cover retrieval,
prompt construction, LLM calls, validation, and errors. Export failures are
non-fatal. Optional cost fields: `AI_INPUT_COST_PER_MILLION_USD` and
`AI_OUTPUT_COST_PER_MILLION_USD`.

### Worker, rate limiting, and observability defaults

| Area | Variables and defaults |
| --- | --- |
| Webhook worker | `WEBHOOK_WORKER_ENABLED=false`; poll interval 2.0 s, batch 10, concurrency 5, max attempts 5, retry delay 5–300 s, lease 300 s |
| Rate limiting | `RATE_LIMIT_ENABLED=true`; Redis fixed-window limits for login, registration, and installation management; fails open with a warning if Redis is unavailable |
| Dashboard cookies | `DASHBOARD_COOKIE_SECURE=false` (forced true in production), `DASHBOARD_COOKIE_SAMESITE=lax`, TTL 7 days |
| Telemetry | `OTEL_ENABLED=true`, `METRICS_ENABLED=true`; `/metrics` exposes Prometheus metrics |
| Frontend headers | CSP, HSTS in production, frame/host policy defined in `frontend/security-headers.mjs` |

## Testing and CI

### Backend

Unit tests use SQLite-compatible fixtures. Integration tests need PostgreSQL
with pgvector and Redis. From `backend/`:

```bash
uv sync --extra dev
uv run pytest tests/unit -q

# Integration tests and full suite (values below match compose.yaml host ports)
TEST_DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope_test" \
TEST_REDIS_URL="redis://localhost:6380/0" \
DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope_test" \
REDIS_URL="redis://localhost:6380/0" \
uv run pytest -q
```

Before the first integration run on a new database, create the extension:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

### Frontend

```bash
cd frontend
npm ci
npm run lint
npm run typecheck
npm test
npm run build
```

### CI-equivalent migration checks

```bash
cd backend
uv run alembic heads          # must report exactly one head
uv run alembic upgrade head
uv run alembic check
uv run alembic downgrade base
uv run alembic upgrade head
```

### Verified results

Checked locally on 2026-12-25 against PostgreSQL 17 + pgvector and Redis 7:

- Backend: **521 tests passed** (unit + integration) in 14.08 s.
- Frontend: `npm run typecheck` and `npm run lint` passed; **15 tests passed**
  in 3 files.
- Benchmark unit tests: 11 passed; full benchmark suite ran end to end.

GitHub Actions (`.github/workflows/ci.yml`) runs the backend test suite,
single-head migration check, fresh upgrade/check/downgrade/upgrade, and the
frontend lint, typecheck, tests, and production build on every push to `main`
and on pull requests. The workflow has not been verified by a live GitHub
Actions run from this environment.

## Performance and RAG evaluation

The benchmark harness in `backend/benchmarks/` measures the real FastAPI app,
PostgreSQL/pgvector, Redis, services, and workers. Paid external APIs are
replaced with deterministic offline test doubles. Raw results are committed in
`backend/benchmarks/results/`, with full methodology in
[`docs/performance-benchmarks.md`](docs/performance-benchmarks.md).

**Recorded run:** 2026-12-25 UTC, macOS arm64, 8 CPUs, Python 3.12.16,
PostgreSQL 17.12 with pgvector, Redis 7.4.12. No external APIs were called.

### API latency (ms)

In-process ASGI, 60 requests per endpoint after 3 warmups, concurrency 8.

| Endpoint | p50 | p95 | p99 | Errors |
| --- | ---: | ---: | ---: | ---: |
| `GET /health` | 0.146 | 0.180 | 0.201 | 0 |
| `GET /health/ready` | 5.666 | 15.469 | 17.318 | 0 |
| `GET /metrics` | 0.730 | 0.790 | 0.828 | 0 |
| `GET /api/v1/auth/me` | 6.248 | 8.125 | 9.401 | 0 |
| `GET /api/v1/organizations/{org_id}/overview` | 14.227 | 18.441 | 20.529 | 0 |
| **Pooled (300 requests)** | **5.575** | **14.762** | **18.441** | **0** |

### RAG retrieval latency and evaluation

Dataset: `codescope-rag-eval-v1`, 39 synthetic code chunks, 12 graded queries,
33 relevant query–chunk pairs. Evaluated with `top_k=5`, `min_similarity=0.0`,
5 repeats per query.

| Metric | Measured |
| --- | ---: |
| Recall@5 | 1.0000 |
| Precision@5 | 0.5500 |
| MRR@5 | 1.0000 |

| Retrieval configuration | p50 (ms) | p95 (ms) | p99 (ms) | Calls |
| --- | ---: | ---: | ---: | ---: |
| Evaluation (`top_k=5`, `min_similarity=0.0`) | 1.153 | 1.319 | 1.989 | 60 |
| Default (`top_k=8`, `min_similarity=0.25`) | 0.869 | 0.980 | 1.206 | 60 |

### Indexing throughput

60 source-like files per run, 3 full runs, one incremental no-op run.

| Metric | Measured |
| --- | ---: |
| Total files / chunks written | 180 / 180 |
| Total wall time | 0.132 s |
| Aggregate files per second | 1368.02 |
| Aggregate chunks per second | 1368.02 |
| Incremental no-op (60 unchanged files) | 4.463 ms, 0 chunks written |

### End-to-end PR review

12 seeded PRs, 6 changed files each, 20 seeded RAG context chunks, sequential.

| Metric | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: |
| End-to-end review | 4.330 | 9.487 | 9.487 |
| Provider phase (offline double) | 0.012 | 0.066 | 0.066 |
| Embedding phase (offline double) | 0.088 | 0.101 | 0.101 |

All 12 reviews persisted 12 findings.

### Concurrent background jobs

24 jobs per scenario, worker concurrency 5 via `WebhookWorker.run_once`.

| Scenario | Completed | Success rate | Mean attempts | Jobs/s | Batch p50 / p95 / p99 (ms) |
| --- | ---: | ---: | ---: | ---: | --- |
| Steady state | 24 / 24 | 1.0000 | 1.000 | 211.43 | 35.046 / 59.118 / 59.118 |
| Retry recovery (5 injected transient failures) | 24 / 24 | 1.0000 | 1.208 | 133.74 | 34.629 / 64.056 / 64.056 |

### Interpretation and limitations

- These are single-machine local measurements, not production SLAs or
  capacity guarantees.
- The RAG dataset is small and synthetic. Embeddings use a deterministic
  hashed-lexical test double, so Recall@5, Precision@5, and MRR@5 verify
  retrieval wiring and tenant-scoped pgvector filtering, not production
  semantic quality.
- GitHub, LLM, and embedding calls in benchmarks are offline deterministic
  doubles. Live provider latency will dominate production review and indexing
  time and must be validated with real credentials.
- Re-run the suite before using any number for planning:

```bash
cd backend
PYTHONPATH=src:. uv run python -m benchmarks.run_all \
  --database-url postgresql+asyncpg://codescope:changeme@localhost:5433/codescope_benchmark \
  --redis-url redis://localhost:6380/0
```

## Security and reliability

- **Authentication.** Passwords use scrypt. Session cookies are HMAC-signed,
  `HttpOnly`, and configurable `Secure`/`SameSite`. Login fails closed when
  `DASHBOARD_SESSION_SECRET` is unset.
- **Authorization and RBAC.** Registration creates an OWNER membership.
  Installation association, repository sync, and index triggers require
  OWNER or ADMIN. Dashboard reads require organization membership.
- **Tenant isolation.** Composite foreign keys keep child rows consistent
  with their parent organization. Dashboard queries filter by the verified
  membership organization. Retrieval filters by both `organization_id` and
  `repository_id` in SQL.
- **CSRF.** State-changing dashboard routes use double-submit CSRF cookies.
- **Webhook security.** Deliveries require a valid HMAC-SHA256 signature and
  are capped by `GITHUB_WEBHOOK_MAX_BODY_BYTES` (default 5 MiB). Receipts are
  durable and idempotent by delivery ID.
- **Rate limiting.** Redis-backed fixed-window limits protect login,
  registration, and installation management. Limits fail open if Redis is
  unavailable and log a warning.
- **API hardening.** Security headers, trusted hosts, request-body cap
  (default 1 MiB on non-webhook routes), production cookie/CORS guards, and
  redacted configuration reprs.
- **Worker reliability.** Receipt and index rows use claims with leases,
  bounded attempts, exponential backoff, and typed permanent/transient errors.
  PR reviews use a savepoint for duplicate-key races so earlier receipt writes
  are not rolled back.
- **Secrets.** Credentials come only from environment variables. Placeholder
  passwords and unsafe production settings are rejected at startup.
- **Observability.** JSON structured logs with correlation IDs, Prometheus
  `/metrics`, and OpenTelemetry traces.

No security certifications or external audits are claimed. See
[`docs/task9-audit.md`](docs/task9-audit.md),
[`docs/task10-audit.md`](docs/task10-audit.md),
[`docs/task11-audit.md`](docs/task11-audit.md), and
[`docs/observability.md`](docs/observability.md).

## Limitations and roadmap

Implemented and tested:

- Multi-tenant auth, RBAC, isolation, GitHub App integration, webhook
  processing, repository indexing, pgvector retrieval, AI review pipeline,
  optional publishing, LangSmith tracing adapter, metrics, CI, and benchmarks.

Known limitations:

- Live GitHub, LLM, embedding, and LangSmith calls were not exercised here
  because no real credentials were available; external behavior is verified
  with test doubles.
- Repository indexing, retrieval quality, and review latency with live
  providers still require separate validation.
- No dead-letter table or queue-depth dashboard; failed rows keep status
  `failed` with a reason.
- No browser/end-to-end frontend tests; visual correctness is not covered by
  automated tests.
- No member invitation, email verification, password reset, or organization
  switching UI.
- Single-region Docker Compose deployment only; horizontal worker scaling is
  not tested.

Potential improvements, not yet implemented:

- Dead-letter workflow and queue-depth metrics.
- Live provider evaluation on a larger, human-labelled retrieval dataset.
- Browser end-to-end tests and deployment manifests beyond Compose.
- Organization/member management flows.

## Contributing and license

There is no `LICENSE` file in this repository, so no license is granted by the
project. There is also no formal contribution policy or code of conduct yet.
For now, open an issue or pull request on
[GitHub](https://github.com/Skhunmeer/CodeScope) to discuss changes.

## Further documentation

- [`docs/performance-benchmarks.md`](docs/performance-benchmarks.md) — benchmark
  environment, methodology, and measured results.
- [`docs/github-webhooks.md`](docs/github-webhooks.md) — webhook receipt
  lifecycle, worker, AI review, and publishing behavior.
- [`docs/github-app-authentication.md`](docs/github-app-authentication.md) —
  GitHub App JWT and installation token flow.
- [`docs/github-installation-sync.md`](docs/github-installation-sync.md) —
  installation association and repository sync rules.
- [`docs/observability.md`](docs/observability.md) — LangSmith, OpenTelemetry,
  and Prometheus design.
- [`docs/task6-audit.md`](docs/task6-audit.md),
  [`docs/task8-audit.md`](docs/task8-audit.md),
  [`docs/task9-audit.md`](docs/task9-audit.md),
  [`docs/task10-audit.md`](docs/task10-audit.md),
  [`docs/task11-audit.md`](docs/task11-audit.md) — engineering audits.
- [`frontend/README.md`](frontend/README.md) — frontend pages, headers, and
  checks.
