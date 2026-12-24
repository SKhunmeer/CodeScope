# CodeScope Frontend (Task 7)

Next.js 14 (App Router) + React 18 + TypeScript + Tailwind CSS +
TanStack Query. Typed API client talks to the FastAPI backend with
credentialed (`credentials: "include"`) requests; the httpOnly session
cookie is set by the backend. No secrets are handled in the browser.

## Run locally

Backend first (from the repo root; Docker Postgres/Redis must be up):

```bash
cd backend
DATABASE_URL=postgresql+asyncpg://codescope:<pw>@localhost:5433/codescope \
REDIS_URL=redis://localhost:6380/0 \
DASHBOARD_SESSION_SECRET=<local-random-secret> \
CORS_ALLOW_ORIGINS=http://localhost:3000 \
.venv/bin/python -m uvicorn codescope.api.app:build_app --factory --port 8000
```

Optional demo data for local preview (demo fixtures, not real GitHub data):

```bash
DATABASE_URL=... REDIS_URL=... DEMO_USER_PASSWORD=demo-password-change-me \
.venv/bin/python scripts/seed_demo_data.py
```

Frontend:

```bash
cd frontend
cp .env.local.example .env.local   # NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
npm install
npm run dev                        # http://localhost:3000
```

## Pages

- `/login` — email + password (real backend session; CSRF double-submit)
- `/` — dashboard (overview counts + recent PRs from the backend)
- `/github` — GitHub App installations + synced repositories
- `/repositories` — search / status filter / pagination
- `/repositories/[repoId]/pull-requests` — PRs with review + publication badges
- `/pull-requests/[prId]` — PR detail + review history
- `/reviews/[reviewId]` — AI review detail: summary, findings (severity
  filter), files reviewed/skipped, GitHub publication panel
- `/publications` — publication attempts by status

Every page handles loading, empty, API error, 401 (session expired ->
login), 403 (no org access), network failure, retry, and stale data.

## Environment variables

| Variable | Required | Notes |
| --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | no | Backend base URL. Default `http://localhost:8000`. |

Backend variables for login: `DASHBOARD_SESSION_SECRET` (required,
login fails closed without it), `DASHBOARD_COOKIE_SECURE`,
`DASHBOARD_SESSION_TTL_SECONDS`, `CORS_ALLOW_ORIGINS`.

## Security headers (Task 10)

Every frontend route returns `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a
`Permissions-Policy`, `Cross-Origin-Opener-Policy: same-origin`,
`Cross-Origin-Resource-Policy: same-origin`, and a `Content-Security-Policy`.
In production (`NODE_ENV=production`), responses also get
`Strict-Transport-Security` and `upgrade-insecure-requests`. `X-Powered-By`
is disabled.

The CSP allows the API origin from `NEXT_PUBLIC_API_BASE_URL` in
`connect-src`; rebuild or restart after changing it. Development mode adds
`'unsafe-eval'` and websockets for Next.js HMR. The policy and header list
live in `security-headers.mjs` and are wired in `next.config.mjs`. See
`docs/task10-audit.md`.

## Checks

```bash
npm run typecheck
npm run lint
npm test
npm run build
npm run screenshots   # needs both servers + demo seed; writes screenshots/
```
