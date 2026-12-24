"""Standalone repository indexing worker entry point (Task 11).

Run as a separate process, never inside the API or webhook HTTP handler:

    codescope-index-worker            # poll loop (needs RAG_ENABLED=true)
    codescope-index-worker --once     # one batch, then exit (ops/manual runs)

``repository_indexes`` is the durable queue populated by the dashboard API
and webhook dispatcher. This process claims jobs with leases and executes
``RepositoryIndexService`` using a short-lived GitHub installation token and
the configured OpenAI-compatible embeddings endpoint.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from typing import TYPE_CHECKING

from codescope.infrastructure.database import engine as engine_mod
from codescope.infrastructure.database.engine import close_database, init_database
from codescope.infrastructure.redis import close_redis, init_redis
from codescope.observability.logging import configure_logging, get_logger
from codescope.observability.metrics import init_metrics
from codescope.services.repository_index_worker import (
    IndexWorkerConfig,
    RepositoryIndexWorker,
)

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)


def build_index_worker(settings: Settings) -> RepositoryIndexWorker:
    """Wire the index worker from settings. Caller inits DB/Redis first."""
    if engine_mod._session_factory is None:  # noqa: SLF001 - engine singleton check
        raise RuntimeError("database not initialised; call init_database(settings) first")
    from codescope.ai.embeddings import build_embedding_provider
    from codescope.integrations.github_app import get_github_app_token_service
    from codescope.services.repository_indexing import RepositoryIndexService

    embedding_provider = build_embedding_provider(settings)
    index_service = RepositoryIndexService(
        get_github_app_token_service(),
        embedding_provider,
        max_file_bytes=settings.rag_max_file_bytes,
        max_files=settings.rag_max_files_per_repository,
        chunk_max_chars=settings.rag_chunk_max_chars,
        chunk_overlap_chars=settings.rag_chunk_overlap_chars,
    )
    return RepositoryIndexWorker(
        engine_mod._session_factory,  # noqa: SLF001
        index_service,
        IndexWorkerConfig.from_settings(settings),
    )


async def _run(settings: Settings, *, once: bool) -> None:
    configure_logging(settings.log_level, settings.log_format)
    init_metrics()
    init_database(settings)
    init_redis(settings)
    worker = None
    try:
        worker = build_index_worker(settings)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, worker.request_stop)
            except (NotImplementedError, RuntimeError):
                pass  # non-Unix fallback: Ctrl-C via KeyboardInterrupt below

        logger.info(
            "rag.index_worker_process_started",
            worker_id=worker.worker_id,
            once=once,
        )
        if once:
            processed = await worker.run_once()
            logger.info("rag.index_worker_once_complete", processed=processed)
            return
        await worker.run_forever()
    except KeyboardInterrupt:
        logger.info("rag.index_worker_interrupted")
    finally:
        if worker is not None:
            await worker.aclose()
        await close_redis()
        await close_database()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CodeScope repository indexing worker")
    parser.add_argument("--once", action="store_true", help="process one batch and exit")
    args = parser.parse_args(argv)

    from codescope.config import get_settings

    settings = get_settings()
    if not settings.rag_enabled and not args.once:
        print(
            "RAG_ENABLED is false; refusing to start the index worker poll loop. "
            "Set RAG_ENABLED=true or pass --once.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    asyncio.run(_run(settings, once=args.once))


if __name__ == "__main__":
    main()
