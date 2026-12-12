"""
OpenTelemetry tracing foundation.

Controlled by settings:
- OTEL_ENABLED=false            -> no provider, no instrumentation (true no-op)
- OTEL_EXPORTER_OTLP_ENDPOINT   -> OTLP/HTTP exporter when set; unset = SDK traces, no export
- OTEL_TRACES_SAMPLER_ARG       -> sampling ratio in [0, 1]
- OTEL_SERVICE_NAME             -> service.name resource attribute

Trace propagation uses the W3C TraceContext propagator (OTEL default),
so `traceparent` headers flow across services automatically.

Instrumentation prepared (programmatic, not zero-code agent):
- FastAPI   (instrument_app, excludes /metrics and /health* to cut noise)
- SQLAlchemy (engine-level, attached by the database module)
- Redis     (asyncio client)

Call setup_tracing() once at startup before creating the app/engine;
instrument sqlalchemy/redis after their clients exist (see lifespan).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from codescope.observability.logging import get_logger

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)

_provider: Any | None = None


def setup_tracing(settings: Settings) -> Any | None:
    """Build the TracerProvider. Returns None when OTEL is disabled."""
    global _provider  # noqa: PLW0603 — intentional module singleton

    if not settings.otel_enabled:
        logger.info("tracing.disabled", reason="OTEL_ENABLED=false")
        return None

    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    from opentelemetry.propagate import set_global_textmap
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    set_global_textmap(TraceContextTextMapPropagator())

    resource = Resource.create(
        {
            "service.name": settings.otel_service_name,
            "deployment.environment.name": settings.environment,
        }
    )
    provider = TracerProvider(
        resource=resource,
        sampler=ParentBased(TraceIdRatioBased(settings.otel_traces_sampler_arg)),
    )

    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        logger.info("tracing.exporter_configured", endpoint=settings.otel_exporter_otlp_endpoint)
    else:
        logger.info("tracing.no_exporter_configured", note="traces generated but not exported")

    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def instrument_fastapi(app: Any, provider: Any | None) -> None:
    """Instrument FastAPI/ASGI. No-op when provider is None."""
    if provider is None:
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        excluded_urls="health,metrics",
    )


def instrument_sqlalchemy_engine(engine: Any, provider: Any | None) -> None:
    """Attach SQLAlchemy instrumentation to an async engine. No-op when disabled."""
    if provider is None:
        return
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    target = getattr(engine, "sync_engine", engine)
    SQLAlchemyInstrumentor().instrument(engine=target, tracer_provider=provider)


def instrument_redis(provider: Any | None) -> None:
    """Instrument the redis.asyncio client globally. No-op when disabled."""
    if provider is None:
        return
    from opentelemetry.instrumentation.redis import RedisInstrumentor

    RedisInstrumentor().instrument(tracer_provider=provider)


def get_tracer_provider() -> Any | None:
    return _provider


def shutdown_tracing() -> None:
    """Flush and shut down the tracer provider (call at app shutdown)."""
    global _provider  # noqa: PLW0603
    if _provider is not None:
        _provider.shutdown()
        logger.info("tracing.shutdown")
    _provider = None
