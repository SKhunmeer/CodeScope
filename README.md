# CodeScope

AI-powered GitHub Pull Request Review Engine. Connect a GitHub App
installation, sync repositories and pull requests, run AI reviews in a
background worker, publish findings back to GitHub, and browse everything in
the dashboard.

## Repository layout

```
CodeScope/
├── backend/          # FastAPI app, SQLAlchemy models, Alembic migrations, worker, tests
├── frontend/         # Next.js 14 + TypeScript + Tailwind dashboard
├── docs/             # Audit report, webhook/worker/AI docs, observability
├── compose.yaml      # PostgreSQL, Redis, api, worker (profile), frontend
├── .env.example      # Safe env template (copy to .env locally; never commit .env)
└── README.md
```

## Quick start (Docker Compose)

Prerequisites: Docker with Compose v2.

```bash
cp .env.example .env        # then set DASHBOARD_SESSION_SECRET (long random value)
docker compose up -d postgres redis
cd backend && uv run alembic upgrade head && cd ..     # or: DATABASE_URL=... alembic upgrade head
docker compose up -d api frontend
```

- Frontend: http://localhost:3000
- API health: http://localhost:8000/health and /health/ready

Create an account at http://localhost:3000/register (registration creates a
personal organization where you are OWNER). Then install the CodeScope
GitHub App on your account/org, open **Settings**, enter the GitHub
installation ID (from github.com/settings/installations/<ID>), press
**Connect**, then **Sync repositories**.

The webhook worker processes GitHub webhook receipts (PR ingestion, AI
review, publishing). Start it after setting the GitHub App and AI variables
in `.env`:

```bash
docker compose --profile worker up -d worker
```

## Local development (without Docker services for api/frontend)

```bash
docker compose up -d postgres redis       # PostgreSQL :5433, Redis :6380
cd backend && uv sync && uv run alembic upgrade head
uv run uvicorn codescope.api.app:app --reload --port 8000   # terminal 1
uv run codescope-webhook-worker                            # terminal 2 (optional)
cd ../frontend && npm install && npm run dev               # terminal 3, http://localhost:3000
```

Local shell values (host ports differ from Compose service ports):

```bash
export DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
export REDIS_URL="redis://localhost:6380/0"
```

Only set these host-port values outside Docker. Inside Compose the service
names `postgres`/`redis` are used automatically.

## Environment variables

See `.env.example` for the full template. Key groups:

| Area | Variables |
|---|---|
| Core | `DATABASE_URL`, `REDIS_URL`, `ENVIRONMENT`, `LOG_LEVEL` |
| API hardening | `MAX_REQUEST_BODY_BYTES` (default 1 MiB, GitHub webhook has its own cap), `TRUSTED_HOSTS` (required in production, no `*`) |
| Dashboard auth | `DASHBOARD_SESSION_SECRET` (required for login/register), `DASHBOARD_COOKIE_SECURE`, `DASHBOARD_COOKIE_SAMESITE` (lax/strict/none), `DASHBOARD_SESSION_TTL_SECONDS`, `CORS_ALLOW_ORIGINS` |
| GitHub App | `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET` |
| Worker | `WEBHOOK_WORKER_ENABLED`, poll/batch/retry settings |
| AI review | `AI_REVIEW_ENABLED`, `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY`, `AI_API_BASE_URL`, timeouts/retries |
| Publishing | `GITHUB_REVIEW_PUBLISHING_ENABLED`, comment/summary limits |
| Repository indexing (RAG) | `RAG_ENABLED`, `AI_EMBEDDING_MODEL`, `AI_EMBEDDING_API_KEY`, `AI_EMBEDDING_DIMENSIONS` (1536), chunk/size/top-k settings |
| LangSmith tracing | `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT` |
| Frontend | `NEXT_PUBLIC_API_BASE_URL` (browser-visible API URL, default `http://localhost:8000`) |
| Rate limiting | `RATE_LIMIT_ENABLED`, `RATE_LIMIT_TRUSTED_PROXIES`, login/register/installation limit and window variables (see `.env.example`) |

Never commit `.env`, private keys, or API keys. For production set
`ENVIRONMENT=production`, use real secrets, serve the frontend and API over
HTTPS, and point `NEXT_PUBLIC_API_BASE_URL` at the public API URL (rebuild
the frontend image after changing it, since it is baked in at build time).

## Security hardening

- **Security headers:** every API response carries
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and
  `Referrer-Policy: no-referrer`. In production, HTTPS responses also get
  `Strict-Transport-Security` (one year, includeSubDomains).
- **Trusted hosts:** set `TRUSTED_HOSTS` to the Host names the API serves
  (comma-separated, exact names or `*.example.com`). Requests with any other
  Host header get HTTP 400 with the standard JSON error envelope. It is
  required in production and `*` is not allowed there.
- **Request body limit:** API routes reject bodies over
  `MAX_REQUEST_BODY_BYTES` (default 1 MiB) with HTTP 413. `POST
  /webhooks/github` is exempt here because it enforces its own
  `GITHUB_WEBHOOK_MAX_BODY_BYTES` cap while streaming.
- **Cookies:** session and CSRF cookies use `HttpOnly`/`Secure` rules above
  and a configurable `SameSite` (`DASHBOARD_COOKIE_SAMESITE`, default `lax`).
  Use `none` only for cross-site deployments over HTTPS.
- **CORS:** origins come from `CORS_ALLOW_ORIGINS`; production rejects `*`
  and localhost origins. `Retry-After` and `X-Request-ID` are exposed to
  allowed origins.
- **Frontend headers (Task 10):** every Next.js route returns
  `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy`,
  `Cross-Origin-Resource-Policy`, and a `Content-Security-Policy` that allows
  the `NEXT_PUBLIC_API_BASE_URL` origin. Production adds
  `Strict-Transport-Security` and `upgrade-insecure-requests`, and
  `X-Powered-By` is disabled. See `docs/task10-audit.md`.

## API rate limiting

Sensitive endpoints are protected by Redis-backed fixed-window limits:

- `POST /api/v1/auth/login`: 10 per 5 minutes per client IP and 5 per
  15 minutes per normalized email (strict).
- `POST /api/v1/auth/register`: 5 per 10 minutes per client IP and 3 per
  hour per normalized email (strict).
- `POST /api/v1/organizations/{org_id}/installations` and its `/{row_id}/sync`:
  30 per minute per client IP and 20 per minute per user (moderate).

Exceeding a limit returns HTTP 429 with the standard JSON error envelope
(`error.code = "RATE_LIMITED"`) and a `Retry-After` header in seconds.
GitHub webhook deliveries are not rate-limited by these user policies, so
genuine GitHub retries are not blocked.

All limits are configurable with the `RATE_LIMIT_*` variables in
`.env.example`. Counters are stored in Redis and shared by all API
instances, using an atomic Lua script per increment. Client IPs, emails, and
user ids are hashed before they enter Redis keys; raw identifiers are not
logged.

Set `RATE_LIMIT_TRUSTED_PROXIES` only to the IPs/CIDRs of your reverse
proxies. When it is empty (the default), `X-Forwarded-For` is ignored. When a
request arrives from a trusted proxy, the header is read right to left and
the first untrusted hop is used; malformed headers fall back to the direct
peer address.

**Redis outage behavior:** the limiter fails open. If Redis is missing or a
Redis call fails, the request is allowed and a
`rate_limit.redis_unavailable` warning is logged; limits are not enforced
until Redis recovers. `/health/ready` reports Redis as degraded at the same
time. Keep other controls (WAF, proxy limits) in place if Redis can be down.
See `docs/task8-audit.md` for details.

## Repository code indexing (RAG)

Set `RAG_ENABLED=true` and an embedding model to index repository code.
Code is fetched from GitHub, split into chunks, embedded, and stored in
PostgreSQL with pgvector (`vector(1536)`).

- The API only enqueues index work. Run the index worker as a separate
  process: `uv run codescope-index-worker` (Compose profile `index-worker`).
- Owners and admins trigger an index from Settings, or with
  `POST /api/v1/organizations/{org_id}/repositories/{repo_id}/index`.
- `GET` on the same path returns the index status: `pending`, `queued`,
  `indexing`, `ready`, or `failed`. Settings and Repositories show this
  status.
- Repository sync enqueues active repositories and removes indexes for
  repositories GitHub no longer reports.
- When enabled, AI reviews retrieve code chunks for the PR and add them to
  the prompt in a separate untrusted block. The review detail page shows
  the retrieved files with similarity scores.

`LANGSMITH_TRACING=true` sends retrieval, prompt, LLM, and validation steps
to LangSmith; unset keys make tracing a no-op. See `docs/observability.md`.

## Tests

```bash
cd backend
uv sync
DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope" \
REDIS_URL="redis://localhost:6380/0" \
uv run pytest -q            # unit tests run on SQLite; integration tests need PostgreSQL and Redis

cd ../frontend
npm run typecheck && npm run lint && npm test
```

## Docs

- `docs/task6-audit.md` — repository audit: what is implemented, partial,
  demo-only, missing, and production blockers.
- `docs/task9-audit.md` — production hardening: security headers, trusted
  hosts, request size limit, cookie/CORS settings, tests, and limits.
- `docs/task10-audit.md` — frontend security headers and CSP.
- `docs/github-webhooks.md` — webhook receipt lifecycle, worker, AI review,
  and publishing behavior.
- `docs/github-app-authentication.md`, `docs/github-installation-sync.md` —
  GitHub App token and installation sync details.

## Notes

- Demo seed (`backend/scripts/seed_demo_data.py`) creates a clearly labelled
  local demo account. It is a fixture, not real GitHub data.
- AI review and GitHub publishing are disabled by default flags; enable them
  only after configuring provider/GitHub credentials.
