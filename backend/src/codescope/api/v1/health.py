"""
Health and readiness endpoints.

GET /health        — liveness probe (always 200 if the process is running)
GET /health/ready  — readiness probe (checks PostgreSQL and Redis)
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from codescope.infrastructure.database.engine import (
    check_database_connectivity,
    check_pgvector_availability,
)
from codescope.infrastructure.redis import check_redis_connectivity
from codescope.observability.logging import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Liveness probe",
    response_description="Application is running",
)
async def health() -> dict[str, str]:
    """
    Liveness endpoint.

    Returns 200 as long as the process is alive.
    Does not check dependencies — use /health/ready for that.
    """
    return {"status": "ok"}


@router.get(
    "/health/ready",
    summary="Readiness probe",
    response_description="Application and all dependencies are ready",
)
async def ready() -> JSONResponse:
    """
    Readiness endpoint.

    Checks PostgreSQL connectivity, pgvector extension, and Redis.
    Returns 200 if all dependencies are reachable, 503 otherwise.

    Response body always contains per-dependency status.
    Connection strings and credentials are never included in the response.
    """
    db_status = await check_database_connectivity()
    pgvector_status = await check_pgvector_availability()
    redis_status = await check_redis_connectivity()

    all_ok = (
        db_status["status"] == "ok"
        and pgvector_status["status"] == "ok"
        and redis_status["status"] == "ok"
    )
    http_status = 200 if all_ok else 503

    body = {
        "status": "ok" if all_ok else "degraded",
        "dependencies": {
            "database": db_status,
            "pgvector": pgvector_status,
            "redis": redis_status,
        },
    }

    if not all_ok:
        logger.warning(
            "readiness_check_failed",
            database=db_status["status"],
            pgvector=pgvector_status["status"],
            redis=redis_status["status"],
        )

    return JSONResponse(status_code=http_status, content=body)
