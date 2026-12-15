# CodeScope — Task 6 Repository Audit

Date: 2026 audit pass, HEAD `8e14617` (clean, pushed to `main`).
Method: read-only inspection of every frontend route, backend API/service/model/
worker/migration, auth, GitHub App integration, AI pipeline, Docker/env config,
plus full test-suite runs. No code was changed for this audit.

## Fully implemented

- **Auth (login):** `POST /api/v1/auth/login|logout`, `GET /me`, `GET /csrf`
  (`backend/src/codescope/api/v1/auth.py`). scrypt password hashing and
  HMAC-signed session cookies via stdlib only
  (`services/dashboard_auth.py`). Login fails closed with 503 when
  `DASHBOARD_SESSION_SECRET` is unset. CSRF double-submit on logout.
  Session cookie is httpOnly, SameSite=Lax, Secure in production.
- **Dashboard read APIs:** 7 org-scoped GET endpoints (overview, installations,
  repositories, repo pull-requests, PR detail, review detail, publications).
  Every endpoint requires a logged-in user plus an active membership in the
  target org (`require_org`); cross-tenant access returns 403/404.
- **Roles/permissions model:** `OrgRole` OWNER/ADMIN/MEMBER and `Permission`
  enum with `require_permission` (`auth/context.py`); DB-backed resolution in
  `services/tenant_context.py` (active user + membership + org enforced).
- **GitHub App services:** JWT + installation-token minting/cache
  (`integrations/github_app/`); installation association with proof of
  ownership (token mint + identity check, idempotent, claimed-conflict error)
  and full lifecycle (suspend/unsuspend/delete, out-of-order safe)
  (`services/github_installations.py`); repository sync that fetches the full
  listing before writing, hard-fails on ownership conflict, deactivates
  (never deletes) missing repos (`services/github_repo_sync.py`).
- **Webhooks:** `POST /webhooks/github` with body-size cap, signature
  verification (401 bad signature / 500 unconfigured), durable idempotent
  receipts (202 new / 200 duplicate). Worker + dispatcher process receipts:
  installation events, `installation_repositories` auto-sync for associated
  installations, PR ingestion, PR files, AI review, publication intent.
  Association is deliberately never created from a webhook alone (security).
- **AI review:** provider abstraction (OpenAI-compatible + Anthropic),
  bounded retries/timeouts, structured-output validation that drops bad
  findings and rejects unreviewed files (`ai/validation.py`), review service
  with dedupe key (PR, head SHA, prompt version) and stale-safe identity
  (`services/pull_request_reviews.py`).
- **Publishing:** intent-first publication rows, claim/lease batches, live
  head check, marker-based reconciliation (never blind re-POST after an
  uncertain outcome), superseded/stale handling, one bounded summary-only
  retry after 422 (`services/github_review_publishing.py`).
- **Platform:** `/health`, `/health/ready` (DB + pgvector + Redis),
  Prometheus `/metrics`, correlation/logging middleware, unified error
  envelope, CORS, 8 Alembic migrations (single head `b2c3d4e5f6a7`),
  fresh-database `alembic upgrade head` verified.
- **Frontend:** all 13 pages call real backend APIs via typed client
  (`frontend/src/lib/api.ts`) with loading/empty/error/stale states.
  `/app/activity` is a redirect to `/app/history`. No fake buttons,
  hardcoded statistics, or mock repositories were found (grep clean).
  401 handling routes to login with `reason=expired`.

## Partially implemented

- Installation association and repository sync exist as services with
  integration tests, but have **no HTTP endpoint** — a dashboard user cannot
  link an installation or trigger a sync. The dispatcher auto-syncs repos
  only for already-associated installations.
- Dashboard read APIs check membership only; role permissions are enforced
  inside services (association) but not exposed per-endpoint for reads
  (all GET, low risk — kept as designed).
- AI review and GitHub publishing are implemented but disabled by default
  (`AI_REVIEW_ENABLED=false`, `GITHUB_REVIEW_PUBLISHING_ENABLED=false`) and
  need credentials (see blockers).
- `/health/ready` requires the pgvector extension, but no migration creates
  it (no model uses a Vector type). Fresh databases report degraded readiness.

## Demo-only (labelled, never presented as real)

- `backend/scripts/seed_demo_data.py` — fixture seed (`demo@codescope.local`),
  clearly documented as demo-only.
- `DemoStrip` banner in the frontend marking local demo data.
- Landing-page hero review card, labelled as a demo example.
- Test fakes (fake GitHub client, fake AI provider) in unit/e2e tests.

## Missing integrations (fixed in Task 6 milestones after this audit)

1. User registration endpoint + sign-up page (login existed; no way for a new
   user to create an account without the seed script).
2. HTTP endpoints to associate a GitHub installation and trigger repository
   sync, plus settings-page actions.
3. Dockerfiles and Compose services for api/worker/frontend (Compose had
   only postgres + redis, so a fresh clone could not run the app via Docker).
4. pgvector extension migration.
5. `README.md` was stale (claimed frontend is a placeholder; cited a
   nonexistent `/health/live` route).

## Production blockers

- **No live credentials locally:** local `.env` contains only the 20 base
  keys (DB/Redis/logging/metrics). No `GITHUB_APP_ID`, private key, webhook
  secret, AI key, or `DASHBOARD_SESSION_SECRET`. Dashboard login therefore
  fails closed (503) until a secret is set. All GitHub/AI verification this
  task is via mocks/fakes — no live provider or GitHub App call was made.
- **Not built (gaps, out of scope here):** email verification, password
  reset, member invites/management UI, org-creation UI (registration creates
  a personal org), rate limiting.
- **Legacy:** `api/deps.py` temporary `X-User-Id` header auth (dev/test only,
  fail-closed in production, not wired to dashboard routes) — remove later.

## Baseline test results at audit time

- Backend unit (SQLite/fakes): 299 passed, 63 PostgreSQL-dependent skipped.
- Backend integration with PostgreSQL at host port 5433: 68 passed.
- Frontend: `tsc --noEmit` clean, `next lint` clean, vitest 8 passed.
- Fresh-database Alembic upgrade to head: passed.
- `/health`: ok. `/health/ready`: degraded (pgvector extension missing only).

## Task 6 changes made after this audit

- `ba51765` docs + registration: `POST /api/v1/auth/register` creates a user,
  a personal organization, and an OWNER membership, then logs in (same
  scrypt/session/CSRF machinery and 503 fail-closed behavior as login).
  Frontend: `/register` page mirroring the login design, sign-up link on
  login, `api.register` + `auth.register`.
- `6b40352` GitHub endpoints: `POST /{org_id}/installations` (associate) and
  `POST /{org_id}/installations/{row_id}/sync` — authenticated, tenant
  context resolved from the database, `INSTALL_MANAGE` required (OWNER/ADMIN),
  CSRF enforced, 503 when the GitHub App is unconfigured. Settings page gains
  a connect form and per-installation **Sync repositories** button showing the
  real sync report counts.
- `1ef5452` production config: pgvector migration `c3d4e5f6a7b8` (fixes
  degraded readiness on fresh databases), backend/frontend Dockerfiles,
  Compose `api` + `frontend` services and a profile-gated `worker`,
  `.env.example` dashboard-auth section, README rewritten with accurate
  run steps (the old README called the frontend a placeholder).

## Final verification results (observed this session)

- Backend: `pytest tests/unit tests/integration` with PostgreSQL —
  **370 passed**, 1 warning (Starlette deprecation). Includes 8 new tests
  (4 registration, 4 installation endpoints) using fake GitHub services.
- Backend compile: `compileall` clean. No ruff configured/installed in the
  venv, so no linter run was claimed.
- Frontend: production `next build` passed (dev server stopped first, fresh
  `.next`), `tsc --noEmit` clean, `next lint` clean, vitest **8 passed**.
- Migrations: fresh database upgraded to single head `c3d4e5f6a7b8`;
  `pg_extension` contains `vector`. Local database migrated the same way.
- Docker: `docker compose config` valid; `api` and `frontend` images build;
  `api` container started and reported healthy; `/health` ok and
  `/health/ready` ok (database, pgvector, redis). Containers stopped after
  the check; the existing host dev servers (:8000 screen `codescope-be`,
  :3000 screen `codescope-fe`) were restarted and respond 200.
- Secrets: no `.env`, `.env.local`, keys, or `.pem` files tracked by git;
  working tree clean before push.

## Mocked vs live verification

- **Mocked/faked:** all GitHub App calls (installation lookup, repository
  listing, token mint) via fake clients/stub token service in tests; all AI
  provider calls via fake providers. No live GitHub or AI request was made:
  local `.env` has no GitHub App credentials, webhook secret, AI key, or
  dashboard session secret, so those paths fail closed with honest errors.
- **Real:** PostgreSQL/Redis-backed integration tests, fresh-database
  migrations, Docker image builds, container health/readiness, frontend
  production build, and the full HTTP auth/dashboard surface via TestClient.

## Required environment variables (names only)

Core: `DATABASE_URL`, `REDIS_URL`. Dashboard auth:
`DASHBOARD_SESSION_SECRET`. GitHub App: `GITHUB_APP_ID`,
`GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`. AI:
`AI_REVIEW_ENABLED`, `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY`. Publishing:
`GITHUB_REVIEW_PUBLISHING_ENABLED`. Worker: `WEBHOOK_WORKER_ENABLED`.
Full annotated list in `.env.example`.

## Remaining blockers / gaps

- Live end-to-end (real GitHub App install → webhook → AI review → published
  review) still needs real GitHub App + AI provider credentials; the code
  paths are tested with fakes only.
- Email verification, password reset, member invite/management UI, and rate
  limiting are not built.
- Legacy `X-User-Id` header auth in `api/deps.py` (dev/test only) should be
  removed in a later cleanup.
- Frontend production image bakes `NEXT_PUBLIC_API_BASE_URL` at build time;
  production deploys must rebuild with the public API URL.
