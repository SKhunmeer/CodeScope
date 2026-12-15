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
| Dashboard auth | `DASHBOARD_SESSION_SECRET` (required for login/register), `DASHBOARD_COOKIE_SECURE`, `DASHBOARD_SESSION_TTL_SECONDS` |
| GitHub App | `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET` |
| Worker | `WEBHOOK_WORKER_ENABLED`, poll/batch/retry settings |
| AI review | `AI_REVIEW_ENABLED`, `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY`, `AI_API_BASE_URL`, timeouts/retries |
| Publishing | `GITHUB_REVIEW_PUBLISHING_ENABLED`, comment/summary limits |
| Frontend | `NEXT_PUBLIC_API_BASE_URL` (browser-visible API URL, default `http://localhost:8000`) |

Never commit `.env`, private keys, or API keys. For production set
`ENVIRONMENT=production`, use real secrets, serve the frontend and API over
HTTPS, and point `NEXT_PUBLIC_API_BASE_URL` at the public API URL (rebuild
the frontend image after changing it, since it is baked in at build time).

## Tests

```bash
cd backend
uv sync
DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope" \
REDIS_URL="redis://localhost:6380/0" \
uv run pytest -q            # unit tests run on SQLite; integration tests need PostgreSQL

cd ../frontend
npm run typecheck && npm run lint && npm test
```

## Docs

- `docs/task6-audit.md` — repository audit: what is implemented, partial,
  demo-only, missing, and production blockers.
- `docs/github-webhooks.md` — webhook receipt lifecycle, worker, AI review,
  and publishing behavior.
- `docs/github-app-authentication.md`, `docs/github-installation-sync.md` —
  GitHub App token and installation sync details.

## Notes

- Demo seed (`backend/scripts/seed_demo_data.py`) creates a clearly labelled
  local demo account. It is a fixture, not real GitHub data.
- AI review and GitHub publishing are disabled by default flags; enable them
  only after configuring provider/GitHub credentials.
