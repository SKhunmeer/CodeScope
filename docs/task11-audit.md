# CodeScope — Task 11 Engineering Completion Audit

Date: 2026-12-25. Branch: `main`. Scope: inspection and verification of the
repository as it stands at commit `2d93645` (CI workflow), before any Task 11
metrics changes. This audit reports observed results only. It does not claim
live GitHub, AI provider, or LangSmith integration, because no real
credentials were available.

## Verification environment

- Host: macOS (darwin), Python 3.12 via `uv` 0.13.6, Node.js 26.15.0,
  Docker 29.10.1, Docker Compose v5.8.1.
- PostgreSQL 17 with pgvector and Redis 7 ran through `compose.yaml`
  (host ports 5433 and 6380).
- Test database: a separate `codescope_test` database, with the `vector`
  extension created before tests.
- Migration database: a separate `codescope_migrate` database, created empty
  for each check.

## Observed commands and results

Backend, from `backend/` with `TEST_DATABASE_URL` and `TEST_REDIS_URL` set:

| Command | Result |
|---|---|
| `uv run pytest -q` | **502 passed** in 14.57 s (431 unit + 71 integration) |
| `uv run pytest tests/unit -q` | **431 passed** in 8.00 s |
| `uv run pytest tests/integration -q` | **71 passed** in 6.13 s |
| `uv run alembic heads` | one head: `d4e5f6a7b8c9 (head)` |
| `uv run alembic upgrade head` (empty database) | all migrations applied |
| `uv run alembic check` | "No new upgrade operations detected." |
| `uv run alembic downgrade base` then `upgrade head` | passed; `alembic current` = `d4e5f6a7b8c9` |

Frontend, from `frontend/`:

| Command | Result |
|---|---|
| `npm run lint` | no warnings or errors |
| `npm run typecheck` (`tsc --noEmit`) | passed |
| `npm test` | **15 passed** in 3 files |
| `npm run build` | production build passed (15 routes compiled) |

Other checks:

| Command | Result |
|---|---|
| `docker compose config -q` | valid configuration |
| `actionlint .github/workflows/ci.yml` (Docker image) | no findings |

Not run in this audit:

- Live GitHub App calls (install, sync, publish) — no GitHub App credentials.
- Live AI review and embedding calls — no provider API key.
- LangSmith trace export — no LangSmith API key.
- Full Docker image rebuild and container start of API and workers in this
  audit (`compose config` only). Image builds passed in earlier tasks.
- The new GitHub Actions workflow has not run on GitHub yet.

## 1. Backend architecture and modules

Classification: **Implemented and verified** for the running code paths that
unit and integration tests cover.

- `codescope/api/`: FastAPI app factory, lifespan (settings, logging, tracing,
  metrics, DB engine, Redis), v1 routers (`auth`, `dashboard`, `health`,
  GitHub webhook), unified JSON error envelope, correlation IDs, request
  logging, body-size cap.
- `codescope/auth/`: permission model and tenant context resolution.
- `codescope/services/`: auth, dashboard queries, GitHub installations and
  repository sync, webhook receipt processing and dispatch, pull request
  review orchestration, GitHub review publishing, index queue and index
  worker logic, tenant context.
- `codescope/integrations/github_app/`: App JWT, installation token
  minting/cache, REST client.
- `codescope/integrations/github/`: outbound webhook verification helpers.
- `codescope/ai/`: provider abstraction (OpenAI-compatible, Anthropic),
  prompts, structured-output validation, embeddings client.
- `codescope/rag/`: file filtering, chunking, and pgvector retrieval.
- `codescope/observability/`: JSON logging, OpenTelemetry setup, Prometheus
  registry, LangSmith tracing adapter.
- `codescope/infrastructure/`: SQLAlchemy 2.0 async engine/session and models.

## 2. Authentication and authorization

Classification: **Implemented and verified.**

- scrypt password hashing; HMAC-signed session cookies; CSRF double-submit
  cookie on state-changing dashboard routes.
- Registration creates a user, a personal organization, and an OWNER
  membership.
- Login fails closed when `DASHBOARD_SESSION_SECRET` is missing.
- Role checks: OWNER/ADMIN for installation associate/sync and index
  triggers; membership required for all dashboard reads.
- Covered by `tests/unit/test_auth_registration.py`,
  `test_dashboard_api.py`, `test_installation_endpoints.py`,
  `test_rag_dashboard_endpoints.py`, and tenant tests.

Not present: email verification, password reset, member invitation,
organization creation/switching in the UI.

## 3. Multi-tenant isolation

Classification: **Implemented and verified** against real PostgreSQL.

- Composite foreign keys keep child `organization_id` consistent with the
  parent row.
- Every dashboard query filters by `organization_id` from the verified
  membership; browser-supplied org ids are only checked.
- Retrieval filters by both `organization_id` and `repository_id` in SQL.
- Covered by `tests/integration/test_tenant_isolation.py` (14 tests) and
  `test_tenant_isolation_e2e.py` (2 tests).

## 4. Database schema and migrations

Classification: **Implemented and verified.**

- Alembic chain ends at `d4e5f6a7b8c9`, which adds `repository_indexes`,
  `code_chunks` (`vector(1536)`), and RAG metadata columns on
  `pull_request_reviews`.
- Fresh upgrade, autogenerate drift check, full downgrade, and re-upgrade all
  pass on an empty PostgreSQL 17 + pgvector database (see results above).
- Integration tests create and drop schema directly from model metadata, so
  they pass only when the `vector` extension exists. The new CI job creates
  that extension before tests.

## 5. GitHub App integration and webhook processing

Classification: **Implemented but not fully verified.** Unit and integration
tests use fakes; no live GitHub App was exercised here.

- App JWT signing, installation token exchange and cache, installation
  association with ownership proof, lifecycle webhook handling, full
  repository sync with deactivate/reactivate and ownership conflict errors.
- Webhook signature verification, size cap, durable receipts, polling worker
  with leases, retries with backoff, permanent vs transient errors, PR and PR
  file ingestion.
- Repository sync also enqueues indexing for active repositories and purges
  indexes of deactivated repositories when RAG is enabled.
- Covered by the GitHub, webhook, installer, sync, and publishing test files.

External requirement: a real GitHub App (ID, private key, webhook secret)
installed on a test account.

## 6. AI review pipeline

Classification: **Implemented but not fully verified.** All provider calls in
tests use fakes.

- Provider abstraction with bounded retries, prompt-injection-resistant
  prompts with untrusted data blocks, structured output validation, dedupe
  key (PR, head SHA, prompt version), review and finding persistence.
- RAG context is retrieved when enabled and injected in a separate untrusted
  block; prompt version was bumped. Review rows store `rag_enabled`,
  `rag_chunk_count`, and bounded `rag_sources`.
- Conflict handling in `PullRequestReviewService` uses a savepoint
  (`begin_nested`) so a duplicate review does not roll back earlier writes in
  the same receipt transaction.
- Covered by `test_pull_request_reviews.py`, `test_ai_validation.py`,
  `test_ai_providers.py`, and `test_rag_review_integration.py`.

External requirement: a provider API key and model name. Review quality was
not evaluated against real pull requests.

## 7. RAG indexing and retrieval

Classification: **Implemented and verified at the code and database level.**
Embedding calls were faked.

- Language-aware file filtering, deterministic boundary-aware chunking with
  overlap, batching embeddings client with dimension validation.
- Index queue with status/lease/retry columns; index worker process
  (`codescope-index-worker`); incremental update by blob/content hash; stale
  chunk deletion; purge of deactivated repositories and installations.
- Retrieval: pgvector cosine search scoped by organization and repository,
  similarity threshold, top-k and total character budget.
- Verified by `test_rag_chunking.py` (29 tests), `test_rag_indexing.py`
  (11 tests), `test_repository_index_worker.py` (11 tests), and
  `test_rag_pgvector.py` (3 integration tests on real pgvector).
- Index status and trigger endpoints are covered by
  `test_rag_dashboard_endpoints.py` (5 tests).

External requirement: an embeddings endpoint and model (`AI_EMBEDDING_MODEL`,
`AI_EMBEDDING_API_KEY`). Real embedding quality and retrieval relevance were
not measured; there is no retrieval evaluation dataset.

## 8. Durable queues and background workers

Classification: **Implemented and verified** with fakes and a real database.

- Webhook receipts are durable rows claimed with leases; the API enqueues and
  returns 202. The webhook worker is a separate process
  (`codescope-webhook-worker`, Compose profile `worker`).
- Index requests are durable rows processed by the index worker
  (`codescope-index-worker`, Compose profile `index-worker`).
- Both workers have graceful shutdown that closes DB, Redis, HTTP, and
  tracing clients.
- Retries have caps and backoff; permanent failures are marked on the row.

Remaining limitation: no dead-letter table; permanently failed rows stay in
place with status `failed` and a reason. There is no queue-depth dashboard.

## 9. Security controls

Classification: **Implemented and verified** by unit tests.

- Webhook HMAC verification before processing; unsigned requests rejected.
- Security headers, trusted hosts, request body cap, production cookie and
  CORS guards, trusted-proxy handling.
- Redis-backed rate limits on login, registration, and installation
  management; fail-open with a warning when Redis is down.
- Tenant-scoped SQL with parameter binding; no raw diffs or secrets logged.
- Covered by `test_security_middleware.py`, `test_rate_limiting.py`,
  `test_github_webhook_signature.py`, and the real-Redis integration test.

## 10. Frontend functionality

Classification: **Implemented but not fully verified.** Type checks, lint,
unit tests, and the production build pass; pages were not opened in a browser
during this audit.

- Login/register, overview, repositories list, per-repository pull requests,
  PR detail, review detail, history/publications, activity, analytics, and
  settings.
- Settings shows installation connect/sync, per-repository index status, and
  an index trigger for owners and admins.
- Review detail shows RAG chunk count and retrieved sources.
- Loading, empty, error, and stale states use a shared UI kit.
- Tests cover the API client, components, and security headers (15 tests).

Gap: no browser/end-to-end tests. Visual correctness is unverified here.

## 11. Observability and metrics

Classification: **Partially implemented.**

- Prometheus registry at `/metrics` with HTTP request count/latency, database
  and Redis gauges, and bounded-label counters for webhook receipts, GitHub
  publications, AI reviews, RAG index runs, RAG retrieval, embedding
  requests, and LangSmith traces.
- OpenTelemetry tracing for HTTP, SQLAlchemy, and Redis. JSON logs with
  correlation IDs.
- LangSmith tracing adapter is optional and a no-op when disabled; it is
  unit tested but has not exported traces to a real LangSmith project.
- Missing before Task 11 metrics work: index job submit counts, files/chunks
  processed totals, retrieval chunk-count and empty-result metrics,
  similarity distribution, RAG context availability and preparation timing
  in reviews. Task 11's metrics commit adds these.

## 12. CI and test coverage

Classification: **Implemented, not yet run on GitHub.**

- New workflow `.github/workflows/ci.yml` runs:
  - backend: `uv sync --frozen --extra dev`, create pgvector extension,
    `uv run pytest -q`, single-head check, fresh `alembic upgrade head`,
    `alembic check`, downgrade and upgrade;
  - frontend: `npm ci`, lint, typecheck, tests, production build.
- Services: `pgvector/pgvector:pg17` and `redis:7-alpine`.
- Permissions are `contents: read`, caches are enabled, and no secrets are
  used or printed.
- Locally, the same commands passed (see results above). The workflow itself
  was validated with `actionlint` only. No GitHub Actions run has been
  observed.
- Coverage measurement is configured in `pyproject.toml` but no coverage
  percentage is recorded here. Tests use fakes for GitHub, AI, and LangSmith,
  so they do not prove live integration.

## 13. Docker and deployment configuration

Classification: **Implemented, partially verified.**

- Backend and frontend Dockerfiles; Compose services for postgres, redis,
  api, webhook worker, index worker, and frontend; health checks; named
  volumes.
- `docker compose config -q` passes.
- Image builds and full-stack startup were verified in earlier tasks, not
  rebuilt in this audit.
- No deployment manifest beyond Compose (no Vercel/Render/Neon/Upstash
  configuration in the repo).
- Migration runs are not automatic on container start; run
  `alembic upgrade head` before starting the API on a new database.

## Missing environment variables (required for full function)

- Always: `DATABASE_URL`, `REDIS_URL`, `DASHBOARD_SESSION_SECRET`.
- Production: `TRUSTED_HOSTS`, `CORS_ALLOW_ORIGINS`,
  `NEXT_PUBLIC_API_BASE_URL` (baked in at frontend build time), real
  non-placeholder database and Redis passwords.
- GitHub: `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`.
- AI review: `AI_REVIEW_ENABLED`, `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY`.
- RAG: `RAG_ENABLED`, `AI_EMBEDDING_MODEL`, and
  `AI_EMBEDDING_API_KEY` or `AI_API_KEY`; `AI_EMBEDDING_DIMENSIONS` must stay
  1536.
- LangSmith: `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`,
  `LANGSMITH_PROJECT` (optional).

The full template is `.env.example`.

## External services and credentials needed

- GitHub App with repository and pull request permissions, installed on a
  test account or organization.
- PostgreSQL 17 with pgvector.
- Redis 7.
- An OpenAI-compatible chat completions endpoint and an embeddings endpoint
  (can be one provider).
- Optional LangSmith project and API key.

## Known limitations

- No live end-to-end run with real GitHub, AI, embeddings, or LangSmith
  credentials. External behavior is proven only with test doubles.
- Retrieval quality has no evaluation set or reported metrics.
- No dead-letter queue and no queue-depth metric.
- No browser or end-to-end frontend tests; pages were not visually reviewed in
  this audit.
- No backend linter/formatter is configured, so CI has no format check.
- Single-region Compose deployment only; no horizontal worker scaling tests.

## Deployment blockers

- Real secrets for every external service must be created and stored.
- HTTPS termination, `TRUSTED_HOSTS`, `CORS_ALLOW_ORIGINS`, and a public
  `NEXT_PUBLIC_API_BASE_URL` must be set for production.
- Migrations must be run against the production database before the first
  API start.
- The CI workflow must complete successfully on GitHub at least once.

## Remaining operational risks

- Rate limiting fails open when Redis is unavailable.
- Index and review latency depend on external provider throughput; there is
  no autoscaling configuration.
- LangSmith export failures are non-fatal, so trace gaps are possible and
  only counted in metrics.
- Repository sync does not delete repositories; they are deactivated. Index
  data is purged on deactivation only when RAG is enabled.
- The webhook worker and index worker are separate processes. Running only
  the API leaves webhooks and indexing unprocessed.
