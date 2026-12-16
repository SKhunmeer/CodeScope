# CodeScope — Task 8: Production-Grade API Rate Limiting

Date: 2026-12-16. Scope: rate limiting only. Auth, tenant isolation, AI review,
GitHub publishing, and frontend were not changed.

## 1. Architecture implemented

- **Service:** `backend/src/codescope/services/rate_limiting.py`
  - `RateLimiter.check(rules)` runs a Redis Lua script for each rule.
    The script increments the key and sets its expiry in one atomic Redis
    operation, so concurrent requests on one or many API instances share the
    same counter without race conditions.
  - Fixed-window counters. Window length is per rule and configurable.
  - Identifiers are SHA-256 hashed before they become key parts. Keys look
    like `codescope:ratelimit:<policy>:<dimension>:<hash>`; raw IPs, emails,
    and user ids are never in keys.
  - Rejections raise `RateLimitExceededError` with `retry_after`.
- **HTTP helper:** `backend/src/codescope/api/rate_limit.py`
  - Extracts the direct peer IP and `X-Forwarded-For` (only when the peer is
    a configured trusted proxy), builds rules, and calls the app's limiter.
- **Error handling:** `backend/src/codescope/api/errors.py`
  - `RateLimitExceededError` returns HTTP 429 with the existing envelope
    `{"error": {"code": "RATE_LIMITED", "message": "...", "details": null}}`
    and a `Retry-After` header in seconds (minimum 1).
- **App wiring:** `create_app` stores `app.state.rate_limiter =
  RateLimiter(settings)`. No new middleware and no global request limit;
  only the listed endpoint handlers call the limiter.
- **Client IP resolution:**
  - Default: use the direct peer address; ignore `X-Forwarded-For`.
  - `RATE_LIMIT_TRUSTED_PROXIES` is a comma-separated list of IPs/CIDRs.
    Invalid entries are rejected at settings load.
  - If the peer is trusted, parse `X-Forwarded-For` right to left and take
    the first untrusted hop. If the header is missing, too long (>8192
    chars), empty, or contains any non-IP hop, ignore the header and use the
    peer. If every hop is trusted, use the peer.
- **No new third-party dependencies.** Uses the existing `redis` async
  client and its `eval` Lua support.

## 2. Policies and default values

| Policy | Endpoint(s) | Dimensions | Default limit / window |
|---|---|---|---|
| `login` (strict) | `POST /api/v1/auth/login` | client IP; normalized email (lowercase, trimmed) | IP: 10 per 300 s; account: 5 per 900 s |
| `register` (strict) | `POST /api/v1/auth/register` | client IP; normalized email | IP: 5 per 600 s; account: 3 per 3600 s |
| `installation_manage` (moderate) | `POST /api/v1/organizations/{org_id}/installations` and `POST .../{row_id}/sync` | client IP; authenticated user id | IP: 30 per 60 s; user: 20 per 60 s |

- Login/register checks run before account lookup, so the account rule counts
  every attempted identifier (existing or not) with the same 429 body. This
  avoids account enumeration.
- Both associate and sync share the `installation_manage` counters.
- Rate limiting runs after authentication/authorization on installation
  routes (so unauthenticated requests still get 401 and members get 403).
- GitHub webhooks (`POST /webhooks/github`) and all read endpoints are not
  touched by these policies. Webhook deliveries never increment or read
  rate-limit keys, so GitHub retries are unaffected.
- Environment variables (see `.env.example`):
  `RATE_LIMIT_ENABLED` (default `true`), `RATE_LIMIT_TRUSTED_PROXIES`
  (default empty), and limit/window pairs:
  `RATE_LIMIT_LOGIN_IP_LIMIT`, `RATE_LIMIT_LOGIN_IP_WINDOW_SECONDS`,
  `RATE_LIMIT_LOGIN_ACCOUNT_LIMIT`, `RATE_LIMIT_LOGIN_ACCOUNT_WINDOW_SECONDS`,
  `RATE_LIMIT_REGISTER_IP_LIMIT`, `RATE_LIMIT_REGISTER_IP_WINDOW_SECONDS`,
  `RATE_LIMIT_REGISTER_ACCOUNT_LIMIT`,
  `RATE_LIMIT_REGISTER_ACCOUNT_WINDOW_SECONDS`,
  `RATE_LIMIT_INSTALL_IP_LIMIT`, `RATE_LIMIT_INSTALL_IP_WINDOW_SECONDS`,
  `RATE_LIMIT_INSTALL_USER_LIMIT`, `RATE_LIMIT_INSTALL_USER_WINDOW_SECONDS`.

## 3. Files changed

Added:

- `backend/src/codescope/services/rate_limiting.py`
- `backend/src/codescope/api/rate_limit.py`
- `backend/tests/unit/test_rate_limiting.py`
- `backend/tests/integration/test_rate_limiting_redis.py`
- `docs/task8-audit.md`

Modified:

- `backend/src/codescope/config.py` — rate-limit settings and trusted-proxy
  validator.
- `backend/src/codescope/api/app.py` — create the app rate limiter.
- `backend/src/codescope/api/errors.py` — 429 handler with `Retry-After`.
- `backend/src/codescope/api/v1/auth.py` — enforce login/register limits.
- `backend/src/codescope/api/v1/dashboard.py` — enforce installation
  associate/sync limits.
- `.env.example`, `README.md` — configuration and operational docs.

Earlier uncommitted cleanup from Task 6 (deleted legacy `api/deps.py`, its
test, and the corresponding audit note) was kept and not reverted.

## 4. Tests added and results

Unit (`backend/tests/unit/test_rate_limiting.py`, 23 tests):
within limit / exceeding / `Retry-After` countdown, window expiration,
concurrent checks, multiple limiter instances sharing state, Redis missing
and failing (fail open), disabled setting, hashed keys (no raw IP/email),
normalized email keys, invalid trusted-proxy setting, all proxy IP cases
(untrusted peer, trusted proxy, right-to-left chain, malformed/oversized
headers, all-trusted chain, IPv6 normalization), login/register/installation
endpoint limits, 429 envelope and `Retry-After`, account-existence
consistency, webhook endpoint unaffected, and disabled setting on an
endpoint.

Integration with real Redis (`backend/tests/integration/test_rate_limiting_redis.py`,
5 tests):
atomic concurrent increments (100 concurrent checks, limit 10 -> exactly 10
allowed, counter = 100), two separate Redis clients/limiters sharing state,
real key expiry after a 1 s window, TTL present on the key, and fail-open
against an unreachable Redis port.

Final verification results are recorded at the end of this file after the
full suite run.

## 5. Redis failure behavior

- Missing pool (`get_redis` raises `RuntimeError`), provider errors, or any
  Redis command error: the limiter logs `rate_limit.redis_unavailable` with
  policy, reason, and error type only (no identifiers) and allows the
  request. This is fail-open.
- Operational implication: during a Redis outage, sensitive endpoints are
  not rate-limited and remain open to brute-force/abuse attempts until Redis
  is back. `/health/ready` reports Redis degraded at the same time. If Redis
  availability is not guaranteed, add proxy/WAF limits as a backstop and
  alert on `rate_limit.redis_unavailable` and `/health/ready`.
- After Redis recovers, counters start fresh (existing keys persisted by
  Redis AOF/volume survive; lost keys simply reset the window).
- Webhooks do not depend on the limiter at all.

## 6. Security considerations

- Atomic Lua increments prevent race-condition bypasses across instances.
- `X-Forwarded-For` is trusted only from configured proxy IPs/CIDRs; other
  peers always use the direct address. Malformed headers fall back to the
  direct peer and cannot bypass limits.
- Raw identifiers never appear in Redis keys or rate-limit logs. Logs contain
  policy name, dimension, retry-after, and error type only.
- Login/register account rules run before user lookup with identical 429
  responses and messages for existing and unknown accounts; no enumeration
  signal. Registration duplicate-email responses are still reached only while
  under the limit, same as before.
- Limits are enforced per endpoint policy, not globally, so webhook retries
  and read traffic are unaffected.
- Fixed windows allow up to 2x the limit around a window boundary. This is a
  known trade-off chosen for simple atomic Redis operations.

## 7. Remaining limitations

- Fixed-window counting, not sliding-window or token-bucket. Bursts at a
  window boundary can briefly exceed the nominal per-minute rate.
- Fail-open on Redis outage (documented above); there is no local in-memory
  fallback.
- Reverse-proxy trust must be configured explicitly via
  `RATE_LIMIT_TRUSTED_PROXIES`; without it, all clients behind a proxy share
  the proxy address as their IP.
- In-process `TestClient` defaults to peer host `testclient` (not an IP), so
  IP resolution returns `unknown`; proxy resolution is unit-tested directly.
- Rate-limit metrics (e.g., a Prometheus counter for 429s) were not added;
  warnings/access logs and `/metrics` HTTP status labels cover visibility.
- No per-organization custom limits; limits are global per policy and are
  tuned by environment variables.
- Live end-to-end verification still needs real GitHub/AI credentials, as
  noted in Task 6; this task does not change those paths.

## 8. Verification results (observed)

- Backend compile: `compileall` clean; `import codescope.api.app` ok.
- Full backend suite with PostgreSQL + Redis:
  `DATABASE_URL=... REDIS_URL=... pytest -q` -> **393 passed**, 1 warning
  (Starlette `TestClient` deprecation). Includes 23 new unit tests and 5 new
  real-Redis integration tests; existing PostgreSQL integration tests also
  passed against live PostgreSQL.
- Alembic: single head `c3d4e5f6a7b8`; no migration was needed for this task.
  (The integration fixtures drop/recreate tables on the configured local DB;
  the local schema was restored with `alembic stamp base` + `upgrade head`
  afterwards.)
- Docker Compose: `docker compose config` valid; `docker compose up -d
  --build api` built and started the API container; container health became
  `healthy`. `GET /health` -> 200 `{"status":"ok"}`; `GET /health/ready` ->
  200 with database, pgvector, and redis all `ok`.
- Live rate-limit check outside pytest: a temporary uvicorn process on port
  8011 with a session secret and the Compose Redis at `localhost:6380`
  received 10 login attempts and returned HTTP 429 on the 11th with
  `Retry-After: 300` and body
  `{"error":{"code":"RATE_LIMITED","message":"Too many login attempts.
  Try again later.","details":null}}`. Redis contained only hashed
  `codescope:ratelimit:login:*` keys.
- Not live-verified: a real reverse proxy sending `X-Forwarded-For` in front
  of the API. Proxy parsing is covered by unit tests only. Real GitHub/AI
  credentials were still absent (unchanged from Task 6), so those paths
  remain fake-tested only.

## Exact Git status at end of Task 8

Before committing, the working tree contained only the files listed in
section 3 (Task 8 changes plus the earlier Task 6 legacy-auth deletion).
No `.env`, `.env.local`, keys, or `.pem` files were staged or tracked.
