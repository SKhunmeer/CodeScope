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

import json
import time
from typing import Any

from codescope.observability import metrics as metrics_mod
from codescope.observability.logging import bind_request_context, get_logger, new_request_id

logger = get_logger(__name__)

_REQUEST_ID_HEADERS = ("x-request-id", "x-correlation-id")


def _route_template(scope: dict[str, Any]) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None) if route is not None else None
    # Unmatched routes (404s) must not put raw user-supplied paths in labels.
    return path or "unknown"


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


async def _send_json_error(send: Any, status: int, message: str) -> None:
    body = json.dumps(
        {"error": {"code": f"HTTP_{status}", "message": message, "details": None}}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RequestSizeLimitMiddleware:
    """Reject oversized request bodies with 413 and the JSON error envelope.

    The GitHub webhook path is skipped here because that endpoint already
    enforces its own configured body cap while streaming.
    """

    def __init__(
        self,
        app: Any,
        max_body_bytes: int,
        webhook_path: str = "/webhooks/github",
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.webhook_path = webhook_path

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") == self.webhook_path:
            await self.app(scope, receive, send)
            return

        # Quick reject when a valid Content-Length already exceeds the cap.
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        content_length = headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > self.max_body_bytes:
                    await _send_json_error(send, 413, "Request body too large")
                    return
            except ValueError:
                pass

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                # Client disconnected before a full body arrived.
                await self.app(scope, _replay_receive(bytes(body), message), send)
                return
            chunk = message.get("body", b"")
            body.extend(chunk)
            if len(body) > self.max_body_bytes:
                await _send_json_error(send, 413, "Request body too large")
                return
            if not message.get("more_body", False):
                break

        await self.app(scope, _replay_receive(bytes(body), None), send)


class TrustedHostMiddleware:
    """Reject requests whose Host header is not in the allowed list."""

    def __init__(self, app: Any, allowed_hosts: list[str]) -> None:
        self.app = app
        self.allowed_hosts = [host.lower() for host in allowed_hosts if host]

    def _matches(self, host: str, host_without_port: str) -> bool:
        for pattern in self.allowed_hosts:
            if pattern == "*":
                return True
            if pattern.startswith("*."):
                suffix = pattern[1:]
                if host.endswith(suffix) or host_without_port.endswith(suffix):
                    return True
            elif pattern in (host, host_without_port):
                return True
        return False

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not self.allowed_hosts:
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        host = headers.get("host", "").strip().lower()
        host_without_port = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if not host or not self._matches(host, host_without_port):
            await _send_json_error(send, 400, "Invalid host header")
            return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Add standard security response headers if not already present."""

    def __init__(self, app: Any, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        extra: list[tuple[bytes, bytes]] = [
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
        ]
        if self.hsts:
            extra.append(
                (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
            )

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                hdrs = list(message.get("headers", []))
                present = {k.lower() for k, _ in hdrs}
                for key, value in extra:
                    if key not in present:
                        hdrs.append((key, value))
                message = {**message, "headers": hdrs}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _replay_receive(body: bytes, disconnect: dict[str, Any] | None):
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        if disconnect is not None:
            return disconnect
        return {"type": "http.disconnect"}

    return receive
