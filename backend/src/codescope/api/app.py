"""
FastAPI application factory.

create_app(settings) builds a fully wired app:
- lifespan: logging -> tracing -> metrics -> DB/Redis init -> instrumentation,
  and graceful shutdown (Redis, DB pool, tracer) on exit.
- middleware: CorrelationMiddleware (outer) -> MetricsMiddleware -> app.
- unified JSON error handlers.
- routers: health (/health, /health/ready), /metrics (Prometheus).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from codescope.api.errors import register_error_handlers
from codescope.api.middleware import (
    CorrelationMiddleware,
    MetricsMiddleware,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
    TrustedHostMiddleware,
)
from codescope.api.v1.auth import router as auth_router
from codescope.api.v1.dashboard import router as dashboard_router
from codescope.api.v1.health import router as health_router
from codescope.api.v1.webhooks import router as webhooks_router
from codescope.infrastructure.database.engine import (
    close_database,
    init_database,
)
from codescope.infrastructure.redis import close_redis, init_redis
from codescope.observability.logging import configure_logging, get_logger
from codescope.observability.metrics import init_metrics, render_metrics
from codescope.observability.tracing import (
    instrument_fastapi,
    instrument_redis,
    instrument_sqlalchemy_engine,
    setup_tracing,
    shutdown_tracing,
)
from codescope.services.rate_limiting import RateLimiter

if TYPE_CHECKING:
    from codescope.config import Settings
    from codescope.infrastructure.database.engine import AsyncEngine

logger = get_logger(__name__)


def _metrics_endpoint_factory(settings: Settings):
    if not settings.metrics_enabled:
        return None

    async def metrics() -> Response:
        return Response(content=render_metrics(), media_type="text/plain; version=0.0.4")

    return metrics


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings

    configure_logging(settings.log_level, settings.log_format)
    logger.info(
        "app.startup",
        environment=settings.environment,
        app=settings.app_name,
        version=settings.app_version,
    )

    tracer_provider = setup_tracing(settings)
    if settings.metrics_enabled:
        init_metrics()

    init_database(settings)
    init_redis(settings)

    # Instrumentation attaches after clients exist.
    from codescope.infrastructure.database import engine as engine_mod

    engine: AsyncEngine | None = engine_mod._engine
    if engine is not None:
        instrument_sqlalchemy_engine(engine, tracer_provider)
    instrument_redis(tracer_provider)
    instrument_fastapi(app, tracer_provider)

    try:
        yield
    finally:
        logger.info("app.shutdown_started")
        await close_redis()
        await close_database()
        shutdown_tracing()
        logger.info("app.shutdown_complete")


def create_app(settings: Settings) -> FastAPI:
    """Build and return a configured FastAPI application."""
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter(settings)

    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(webhooks_router)
    app.include_router(auth_router)
    app.include_router(dashboard_router)

    metrics_handler = _metrics_endpoint_factory(settings)
    if metrics_handler is not None:
        app.add_api_route(
            "/metrics",
            metrics_handler,
            methods=["GET"],
            include_in_schema=False,
            tags=["observability"],
        )

    # ASGI middleware: last added is outermost. Correlation must wrap
    # metrics so access logs carry request_id context, and security headers
    # must wrap everything except CORS so error responses get them too.
    app.add_middleware(
        RequestSizeLimitMiddleware,
        max_body_bytes=settings.max_request_body_bytes,
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[h.strip() for h in settings.trusted_hosts.split(",") if h.strip()],
    )
    app.add_middleware(MetricsMiddleware, enabled=settings.metrics_enabled)
    app.add_middleware(CorrelationMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    origins = [o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-CSRF-Token"],
            expose_headers=["Retry-After", "X-Request-ID"],
        )

    return app


def build_app() -> FastAPI:
    """Entry point for `uvicorn codescope.api.app:build_app --factory`."""
    from codescope.config import get_settings

    return create_app(get_settings())


# Convenience for `uvicorn codescope.api.app:app` (imports settings eagerly;
# tests should prefer create_app with explicit Settings).
try:
    from codescope.config import get_settings as _get_settings

    app = create_app(_get_settings())
except Exception:  # noqa: BLE001 — app import must not crash without env (e.g. docs)
    app = None  # type: ignore[assignment]
