# CodeScope — Final Audit and Completion Plan

Date: 2026-12-24. Scope: full repository inspection (backend, frontend,
migrations, Docker, tests, docs). This report was written before any
implementation changes for this task.

## Phase 1 — Audit

### 1. Fully implemented and working

- **FastAPI app:** app factory, lifespan (logging, tracing, metrics, DB, Redis),
  unified JSON error envelope, correlation IDs, request logging, Prometheus
  `/metrics`, `/health`, `/health/ready` (DB + pgvector + Redis).
- **Multi-tenant schema:** organizations, users, memberships, installations,
  repositories, pull requests, pull request files, reviews, findings,
  publications, webhook receipts. Tenant consistency is enforced with
  composite foreign keys and server-side `organization_id` filters.
- **Auth:** scrypt password hashing, HMAC session cookies, CSRF double-submit
  on state-changing dashboard routes, registration (user + personal org +
  OWNER membership), login/logout/me/csrf. Login fails closed without
  `DASHBOARD_SESSION_SECRET`.
- **GitHub App integration:** App JWT, installation token minting/cache,
  installation association with ownership proof and lifecycle events, full
  repository sync (no deletes, deactivate missing, ownership conflict hard
  fail), HTTP endpoints for associate/sync (OWNER/ADMIN + CSRF + rate limit).
- **Webhooks:** signature verification, size cap, durable idempotent receipts,
  polling worker with leases, retries with backoff, permanent vs transient
  errors, installation/repository/PR event dispatch, PR file ingestion.
- **AI review pipeline:** provider abstraction (OpenAI-compatible, Anthropic),
  bounded retries, prompt-injection-resistant prompts with untrusted data
  blocks, structured output validation, dedupe key (PR, head SHA, prompt
  version), review + findings persistence.
- **GitHub publishing:** intent-first publication rows, lease/claim batches,
  live head checks, marker reconciliation, summary fallback.
- **Rate limiting:** Redis-backed fixed-window limits (Lua atomic) on login,
  register, installation associate/sync, fail-open with warning on outage.
- **Security hardening:** security headers, trusted hosts, request body cap,
  cookie SameSite, CORS production guards; frontend CSP/HSTS headers
  (Task 10, uncommitted at audit time).
- **Frontend:** Next.js 14 dashboard with login/register, overview, repos, PR
  lists/detail, review detail, history/publications, settings with GitHub
  connect/sync, real typed API client, loading/error/empty/stale states.
- **Infrastructure:** backend/frontend Dockerfiles, Compose services
  (postgres pgvector, redis, api, worker profile, frontend), Alembic
  migrations (single head `c3d4e5f6a7b8`), env template.
- **Tests (observed):** backend unit suite **344 passed**; frontend
  typecheck/lint/tests **15 passed**; frontend build passed.

### 2. Partially implemented

- **pgvector:** extension is installed and checked by `/health/ready`, but no
  table stores vectors and no code reads or writes embeddings.
- **Observability:** OpenTelemetry + Prometheus cover backend HTTP/DB/Redis;
  `docs/observability.md` requires LangSmith for the AI/RAG pipeline, but
  LangSmith is not installed, configured, or traced anywhere.
- **Repository sync:** fetches repository metadata only; no source code is
  fetched, parsed, chunked, or indexed.
- **AI review context:** prompts contain only the PR diff. No repository
  context (related files, callers, types) is retrieved or injected.
- **Frontend lists:** `/app/pull-requests` and `/app/reviews` derive from the
  10 most recent PRs in `/overview` because no org-wide list endpoints exist.

### 3. Missing

- **RAG pipeline (all layers):** no code parsing, chunking, embedding
  provider, embedding storage, repository indexing, incremental update, stale
  chunk deletion, semantic search, retrieval during reviews, context
  injection, retrieval evaluation, or LangSmith tracing. Only the pgvector
  extension exists.
- **Indexing operations:** no index status model, no job/queue for indexing,
  no API endpoint or UI to trigger/observe indexing.
- **Backend account flows:** email verification, password reset, member
  invite/management UI, organization creation/switching UI. Not in this
  task's core RAG scope; left as documented gaps.
- **CI/CD:** no `.github/workflows`; no automated test/build pipeline.
- **Deployment guide:** production deploy steps exist only as README notes.

### 4. Implemented but not properly integrated

- pgvector is provisioned but unused by the application.
- LangSmith is documented as required but not wired.
- The frontend repo settings have no indexing action or status.
- `PromptVersion` / review dedupe does not account for retrieved context.
- Review conflict handling in `PullRequestReviewService` calls
  `session.rollback()` on the whole worker transaction instead of a
  savepoint; concurrent duplicate reviews can roll back earlier PR/file
  writes in the same receipt transaction while still marking the receipt
  completed.

### 5. Demo-only

- `backend/scripts/seed_demo_data.py`, landing-page example review card, and
  the `DemoStrip` banner. Clearly labelled, not presented as real data.

### 6. Test coverage summary

- **Good:** auth, webhooks/signature, receipts, worker retry logic, GitHub
  client/token service, installation lifecycle, repo sync, PR file sync,
  review validation/orchestration, publishing reconciliation, rate limiting
  (unit + real Redis), security middleware, tenant isolation, frontend API
  client/components/headers.
- **Missing:** all RAG components, embeddings, index worker, LangSmith tracer,
  new list endpoints, new index endpoint, migration upgrade/downgrade for new
  tables, evaluation metrics.

### 7. Security vulnerabilities and production blockers

- No live credentials locally (GitHub App, AI key, `DASHBOARD_SESSION_SECRET`,
  LangSmith key). Live GitHub/AI/LangSmith paths cannot be exercised here.
- No RAG means AI reviews lack repository-wide context: a stated core product
  feature is absent.
- Missing CI means regressions are not caught automatically.
- Review conflict transaction bug described in section 4.
- External prerequisites for production: real secrets, HTTPS reverse proxy
  with `TRUSTED_HOSTS`, `CORS_ALLOW_ORIGINS`, `RATE_LIMIT_TRUSTED_PROXIES`,
  and public `NEXT_PUBLIC_API_BASE_URL`.

### 8. Deployment readiness

- Docker Compose config is valid; images build; API and worker start; health
  and readiness pass with Postgres/pgvector/Redis.
- Gaps: no CI pipeline, no production deployment manifest beyond Compose,
  RAG/LangSmith env vars not documented, docs do not describe indexing or
  retrieval behavior.

### 9. Actual end-to-end workflow today

1. Register/login on the frontend (real backend session).
2. Connect a GitHub App installation by numeric ID; backend proves ownership
   by minting an installation token and checking identity.
3. Sync repositories from GitHub; rows upserted/deactivated in PostgreSQL.
4. GitHub delivers webhooks; API verifies signature and stores receipts;
   worker dispatches them.
5. PR webhook ingests PR metadata and files, then calls the AI provider with
   the diff only, validates findings, stores the review, and (if enabled and
   configured) publishes to GitHub with reconciliation.
6. Dashboard shows installations, repositories, PRs, reviews, findings, and
   publication history.
7. **Not present:** repository code indexing, semantic retrieval, repository
   context in prompts, LangSmith traces, RAG evaluation.

## Phase 2 — Prioritized completion plan

### P0 — Critical functionality and security

1. **RAG schema + migration:** `repository_indexes` (status/queue fields,
   tenant-consistent FK) and `code_chunks` (tenant + repository scoped,
   `vector(1536)` embedding column on PostgreSQL, content hash, line range,
   language, chunk index). Add RAG metadata columns to reviews.
2. **Chunking + embeddings:** language-aware file filtering, deterministic
   boundary-aware chunker with overlap and max chars; OpenAI-compatible
   embeddings client with batching, retries, dimension validation.
3. **Repository indexing service + worker:** fetch Git tree/blobs from
   GitHub, incremental update (skip unchanged by blob SHA/content hash),
   stale chunk deletion, index status/lease/retry handling; trigger via
   API endpoint (OWNER/ADMIN, CSRF, rate-limited) and push webhook.
4. **Retrieval with strict isolation:** pgvector cosine search filtered by
   both `organization_id` and `repository_id` in SQL; similarity threshold,
   top-k, bounded context size.
5. **Review integration:** retrieve repository context for the PR, inject it
   into the prompt in a separate untrusted data block, bump prompt version,
   persist RAG metadata; fix review conflict rollback to use a savepoint.

### P1 — Core product functionality

6. **LangSmith tracing:** optional dependency, settings, no-op when disabled;
   trace the full review workflow (retrieval → prompt → LLM → validation)
   with provider/model, prompt version, token usage, latency, errors, and
   optional estimated cost; sanitize inputs.
7. **Frontend integration:** repository indexing action + status in
   Settings/Repositories, RAG context summary on review detail, org-wide
   paginated pull-request and review list endpoints replacing overview-derived
   lists.

### P2 — Production reliability and observability

8. **Metrics:** bounded-label Prometheus counters/histograms for indexing,
   retrieval, embeddings, and LangSmith trace failures.
9. **CI pipeline:** GitHub Actions workflow for backend unit tests + Postgres
   (pgvector) integration tests + Redis tests, and frontend
   typecheck/lint/test/build.

### P3 — UI/UX and documentation

10. **Docs/env:** update `.env.example`, README, `docs/observability.md`,
    webhook docs, and add `docs/task11-audit.md` with observed verification
    results and remaining external configuration requirements.

### Verification plan (Phase 4)

- Backend unit tests; backend integration tests against a dedicated Postgres
  test database (pgvector) and real Redis.
- Frontend typecheck, lint, tests, production build.
- Alembic fresh-database upgrade to head (and downgrade/upgrade check).
- Docker Compose config + backend/frontend image builds; API and worker
  startup; health/readiness checks.
- Auth + tenant-isolation tests; webhook processing; repository indexing;
  actual pgvector retrieval; end-to-end AI review with test doubles for
  external GitHub/AI/LangSmith (no real credentials available).
- GitHub publishing with test configuration (fakes), as existing tests do.
