"""
SQLAlchemy async engine and session factory.

Provides:
- create_engine_from_settings(): builds an AsyncEngine from Settings
- get_async_session(): FastAPI dependency that yields an AsyncSession
- check_database_connectivity(): health/ready probe

No ORM models are defined here — that belongs to Milestone 1.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from codescope.observability.logging import get_logger

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)

# Module-level singletons — initialised once in the lifespan context manager.
_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Create and return an AsyncEngine configured from Settings."""
    return create_async_engine(
        settings.database_url_str,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout,
        pool_pre_ping=True,         # validate connections before use
        echo=settings.database_echo,
    )


def init_database(settings: Settings) -> None:
    """
    Initialise the module-level engine and session factory.
    Call once during application lifespan startup.
    """
    global _engine, _session_factory  # noqa: PLW0603 — intentional module singleton
    _engine = create_engine_from_settings(settings)
    _session_factory = async_sessionmaker(
        _engine,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )
    logger.info("database.initialised", pool_size=settings.database_pool_size)


async def close_database() -> None:
    """
    Dispose the engine connection pool.
    Call during application lifespan shutdown.
    """
    global _engine, _session_factory  # noqa: PLW0603
    if _engine is not None:
        await _engine.dispose()
        logger.info("database.closed")
    _engine = None
    _session_factory = None


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency: yield an AsyncSession per request.

    Usage:
        async def my_endpoint(session: AsyncSession = Depends(get_async_session)):
            ...
    """
    if _session_factory is None:
        raise RuntimeError(
            "Database not initialised. "
            "Ensure init_database() is called during application startup."
        )
    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def check_database_connectivity() -> dict[str, str]:
    """
    Probe database connectivity for the /health/ready endpoint.

    Returns a dict with 'status' ('ok' or 'error') and 'detail'.
    Never raises — always returns a result dict.
    """
    if _engine is None:
        return {"status": "error", "detail": "engine not initialised"}
    try:
        async with _engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        from codescope.observability.metrics import set_database_up

        set_database_up(True)
        return {"status": "ok", "detail": "connected"}
    except Exception as exc:
        logger.warning("database.connectivity_check_failed", error_type=type(exc).__name__)
        from codescope.observability.metrics import set_database_up

        set_database_up(False)
        # Return sanitized error — do not expose connection string details
        return {"status": "error", "detail": "connection failed"}


async def check_pgvector_availability() -> dict[str, str]:
    """
    Probe pgvector for the /health/ready endpoint.

    Checks that the `vector` extension is installed in this database.
    Enabled by the Milestone 0 Alembic migration (CREATE EXTENSION vector).
    Sanitized result only — never raises, never leaks connection details.
    """
    if _engine is None:
        return {"status": "error", "detail": "engine not initialised"}
    try:
        async with _engine.connect() as conn:
            row = (
                await conn.execute(
                    text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
                )
            ).first()
        if row is not None:
            return {"status": "ok", "detail": "extension installed"}
        logger.warning("pgvector.extension_missing")
        return {"status": "error", "detail": "extension not installed"}
    except Exception as exc:
        logger.warning("pgvector.check_failed", error_type=type(exc).__name__)
        return {"status": "error", "detail": "check failed"}
