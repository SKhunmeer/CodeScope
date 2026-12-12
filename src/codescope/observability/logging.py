"""
Structured logging configuration using structlog.

Produces JSON output in production/test environments and
human-readable colored output in development (console format).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import structlog


def new_request_id() -> str:
    """Generate a new request/correlation identifier."""
    return uuid4().hex


@contextmanager
def bind_request_context(request_id: str) -> Iterator[None]:
    """Bind request/correlation IDs to the structlog context for one request.

    Both keys are bound so downstream code can log either name.
    Context is cleared on exit to avoid leaking across requests.
    """
    structlog.contextvars.bind_contextvars(request_id=request_id, correlation_id=request_id)
    try:
        yield
    finally:
        structlog.contextvars.unbind_contextvars("request_id", "correlation_id")


def get_request_id() -> str | None:
    """Return the request ID bound to the current context, if any."""
    ctx = structlog.contextvars.get_contextvars()
    value = ctx.get("request_id") or ctx.get("correlation_id")
    return str(value) if value else None


def configure_logging(log_level: str = "INFO", log_format: str = "json") -> None:
    """
    Configure structlog with shared processors.

    Call once at application startup (inside the lifespan context manager).

    Args:
        log_level:  One of DEBUG, INFO, WARNING, ERROR, CRITICAL.
        log_format: 'json' for machine-readable output, 'console' for development.
    """
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if log_format == "json":
        # Production: machine-readable JSON — one log event per line
        processors: list[structlog.types.Processor] = shared_processors + [
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ]
    else:
        # Development: colored human-readable output
        processors = shared_processors + [
            structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()),
        ]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(log_level)
        ),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Also configure stdlib logging so third-party libraries (uvicorn,
    # sqlalchemy) emit at the correct level.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=logging.getLevelName(log_level),
    )


def get_logger(name: str = "codescope") -> structlog.stdlib.BoundLogger:
    """Return a bound structlog logger for the given name."""
    return structlog.get_logger(name)
