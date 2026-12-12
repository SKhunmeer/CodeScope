# CodeScope

AI-powered GitHub Pull Request Review Engine.

## Repository layout (monorepo)

```
CodeScope/
├── backend/          # FastAPI app, SQLAlchemy models, Alembic migrations, tests (Python/uv)
├── docs/             # Project docs (e.g. observability)
├── frontend/         # Reserved for Next.js/TypeScript/Tailwind (placeholder only for now)
├── compose.yaml      # Local PostgreSQL (pgvector/pg17) and Redis
├── .env.example      # Safe env template (copy to .env locally; never commit .env)
├── .gitignore
└── README.md
```

## Backend (run from `backend/`)

Prerequisites: Python 3.12+, [uv](https://docs.astral.sh/uv/), and Docker (for Postgres/Redis) if using the local stack.

### Install dependencies

```bash
cd backend
uv sync
```

### Environment variables

Create a local `.env` in the repo root (or set env vars in your shell). Required settings include database and Redis URLs used by the app and Alembic (see `backend/src/codescope/config.py` / `.env.example`). Do not commit secrets.

Typical local values (match `compose.yaml` defaults/ports):

```bash
export DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
export REDIS_URL="redis://localhost:6380/0"
export CODESCOPE_ENVIRONMENT="development"
```

### Start PostgreSQL and Redis (repo root)

```bash
docker compose up -d postgres redis
```

Services: Postgres on host `5433` (container `5432`), Redis on host `6380` (container `6379`). Data is persisted in named Docker volumes.

### Run FastAPI (development)

From `backend/`:

```bash
cd backend
uv sync
uv run uvicorn codescope.api.app:app --reload --host 0.0.0.0 --port 8000
```

Health endpoints (examples): `GET /health`, `GET /health/live`, `GET /health/ready`.

### Alembic migrations (from `backend/`)

```bash
cd backend
uv run alembic upgrade head
uv run alembic current
uv run alembic heads
```

To create a new migration after model changes:

```bash
cd backend
uv run alembic revision --autogenerate -m "describe_change"
```

### Run tests (from `backend/`)

PostgreSQL-backed integration tests require a reachable Postgres (e.g. via `docker compose up -d postgres`) and `TEST_DATABASE_URL` (or `DATABASE_URL` depending on fixture configuration):

```bash
cd backend
uv sync
export TEST_DATABASE_URL="postgresql+asyncpg://codescope:changeme@localhost:5433/codescope"
uv run pytest -q
```

## Frontend

`frontend/` is reserved for a future Next.js + TypeScript + Tailwind app. Only `frontend/README.md` is present today.

## Notes

- Do not commit `.env`, `.kiro/settings/mcp.json`, local agent dirs, or generated caches. See `.gitignore`.
- Docker Compose is defined at the repository root (`compose.yaml`).
