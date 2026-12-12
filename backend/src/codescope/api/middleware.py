"""
Pure-ASGI middleware (no BaseHTTPMiddleware quirks):

1. CorrelationMiddleware — request/correlation ID handling.
   - Reads X-Request-ID (falls back to X-Correlation-ID, then generates one).
   - Binds request_id + correlation_id into structlog contextvars so every
     log line in the request carries them.
   - Echoes both IDs back in response headers.

2. MetricsMiddleware — Prometheus HTTP metrics.
   - Records codescope_http_requests_total + duration histogram.
   - Uses the matched route template (e.g. /health/ready) as the label,
     never the raw path, and records status code.
   - Emits one structured access log line (method, route, status, ms).
     Never logs headers, bodies, or query strings (may carry secrets).
"""

from __future__ import annotations

import time
from typing import Any

from codescope.observability import metrics as metrics_mod
from codescope.observability.logging import bind_request_context, get_logger, new_request_id

logger = get_logger(__name__)

_REQUEST_ID_HEADERS = ("x-request-id", "x-correlation-id")


def _route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None) if route is not None else None
    return path or scope.get("path", "unknown")


class CorrelationMiddleware:
    """Bind request/correlation IDs per request and echo them in headers."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        request_id = next(
            (headers[name].strip() for name in _REQUEST_ID_HEADERS if headers.get(name, "").strip()),
            None,
        ) or new_request_id()
        scope["state"] = {**scope.get("state", {}), "request_id": request_id}

        async def send_with_id(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                hdrs = [(k.lower(), v) for k, v in message.get("headers", [])]
                present = {k for k, _ in hdrs}
                if b"x-request-id" not in present:
                    hdrs.append((b"x-request-id", request_id.encode()))
                if b"x-correlation-id" not in present:
                    hdrs.append((b"x-correlation-id", request_id.encode()))
                message = {**message, "headers": hdrs}
            await send(message)

        with bind_request_context(request_id):
            await self.app(scope, receive, send_with_id)


class MetricsMiddleware:
    """Record Prometheus HTTP metrics + one structured access log per request."""

    def __init__(self, app: Any, enabled: bool = True) -> None:
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_code = 500

        async def send_capture(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            duration = time.perf_counter() - started
            route = _route_template(scope)
            method = str(scope.get("method", "GET"))
            metrics_mod.record_http_request(method, route, status_code, duration)
            logger.info(
                "http_request",
                method=method,
                route=route,
                status_code=status_code,
                duration_ms=round(duration * 1000, 2),
            )
