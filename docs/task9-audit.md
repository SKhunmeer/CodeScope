# CodeScope — Task 9: Production Hardening

Date: 2026-12-17. Scope: HTTP security hardening only. Auth logic, tenant
isolation, AI review, GitHub publishing, the webhook flow, and the frontend
were not changed beyond the cookie SameSite setting and response headers.

## 1. What was added

- **Security headers middleware** (`SecurityHeadersMiddleware` in
  `backend/src/codescope/api/middleware.py`):
  - Adds `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and
    `Referrer-Policy: no-referrer` to every HTTP response.
  - Adds `Strict-Transport-Security: max-age=31536000; includeSubDomains`
    only when `ENVIRONMENT=production`.
  - Wraps the app so error responses (400/401/404/413/429/500) get the
    headers too. It does not replace headers already set by a handler.
- **Trusted host middleware** (`TrustedHostMiddleware`):
  - Accepts comma-separated exact hosts and `*.example.com` wildcards.
    Host matching ignores case and an optional port.
  - Rejects missing or unknown Host headers with HTTP 400 and the JSON
    error envelope (`error.code = "HTTP_400"`).
  - Disabled when `TRUSTED_HOSTS` is empty (development default).
  - `TRUSTED_HOSTS` is required in production, and `*` is rejected there.
- **Request body size limit** (`RequestSizeLimitMiddleware`):
  - Rejects bodies over `MAX_REQUEST_BODY_BYTES` (default 1 MiB) with
    HTTP 413 and the JSON error envelope (`error.code = "HTTP_413"`).
  - Checks a valid `Content-Length` first, then counts streamed chunks so a
    missing or false header cannot bypass the cap.
  - Replays the buffered body to the app when the request is allowed.
  - Skips `POST /webhooks/github`, which already enforces its own
    `GITHUB_WEBHOOK_MAX_BODY_BYTES` cap while streaming.
- **Configurable cookie SameSite**:
  - New setting `DASHBOARD_COOKIE_SAMESITE` (`lax` default, `strict`, or
    `none`) applied to session and CSRF cookies on login, register, and the
    CSRF endpoint.
  - `Secure` remains forced in production.
- **CORS hardening**:
  - Production guard requires `CORS_ALLOW_ORIGINS`, rejects `*`, localhost,
    and 127.0.0.1 origins.
  - `Retry-After` and `X-Request-ID` are exposed to allowed origins.
- **Configuration** (`backend/src/codescope/config.py`):
  - `MAX_REQUEST_BODY_BYTES` (>= 1), `TRUSTED_HOSTS` (normalized, lowercase,
    de-duplicated), and `DASHBOARD_COOKIE_SAMESITE` validator.

## 2. Middleware order

Middleware is added so the effective request flow is:

```
CORS -> SecurityHeaders -> Correlation -> Metrics -> TrustedHost -> RequestSizeLimit -> app
```

- CORS stays outermost so preflight requests are handled normally.
- Security headers wrap all other middleware and handlers, including errors.
- Correlation wraps metrics so access logs carry request IDs.
- The body limit runs last, closest to the endpoint, so rejected requests
  are still logged and receive correlation IDs and security headers.

## 3. Files changed

Added:

- `backend/tests/unit/test_security_middleware.py` (19 tests)
- `docs/task9-audit.md`

Modified:

- `backend/src/codescope/api/middleware.py` — security headers, trusted host,
  request size limit.
- `backend/src/codescope/api/app.py` — wire the new middleware.
- `backend/src/codescope/api/v1/auth.py` — cookie SameSite from settings.
- `backend/src/codescope/config.py` — new settings and production guards.
- `.env.example`, `README.md` — configuration and documentation.
- Removed a stray `[TEMPLATE]` first line from `.env.example`.

## 4. Tests added

`backend/tests/unit/test_security_middleware.py`:

- Security headers on success and error responses; HSTS only in production;
  existing handler headers are not overridden.
- Trusted host: empty list disables checking; exact match with port; rejection
  envelope and headers; wildcard matches subdomains only; missing Host header
  rejected.
- Request size: oversized body returns 413 envelope; body within limit reaches
  the endpoint; chunked body over limit rejected without `Content-Length`;
  buffered body replayed intact; `/webhooks/github` exempt from the global cap.
- Settings: trusted hosts normalization; non-positive body limit rejected;
  SameSite validator; production requires trusted hosts; production rejects
  `*`; valid production settings accepted.
- Session and CSRF cookies use the configured `SameSite` and `Secure` flag.

## 5. Verification results (observed)

- New test file: `pytest tests/unit/test_security_middleware.py -q` ->
  **19 passed**.
- Full backend unit suite: **344 passed**, 1 warning (Starlette `TestClient`
  deprecation).
- Full backend suite with PostgreSQL + Redis:
  `DATABASE_URL=... REDIS_URL=... pytest -q` -> **412 passed**, 1 warning.
  The local test schema was restored afterwards with `alembic stamp base` +
  `upgrade head` (single head `c3d4e5f6a7b8`).

## 6. Remaining limitations

- Security headers are set on API responses only. The Next.js frontend does
  not add its own security headers yet (for example CSP or HSTS).
- Header values are fixed; there is no per-route CSP policy.
- The body limit buffers allowed request bodies in memory up to the cap
  (1 MiB by default). The GitHub webhook path keeps its own streaming cap.
- Trusted-host checking does not validate the frontend container directly;
  set `TRUSTED_HOSTS` for the API's public host names in production.
- Live reverse-proxy/TLS verification is still environment-specific; the
  behaviour was checked with in-process HTTP requests only.
