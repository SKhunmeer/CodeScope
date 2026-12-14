"""Standalone webhook processing worker entry point (Task 3.4).

Run as a separate process, never inside the API:

    codescope-webhook-worker            # poll loop (needs WEBHOOK_WORKER_ENABLED=true)
    codescope-webhook-worker --once     # one batch, then exit (ops/manual runs)

Initialisation mirrors the API lifespan (logging, database, Redis)
without serving HTTP. Graceful shutdown: SIGINT/SIGTERM set the worker
stop event; the current batch finishes, then engines/pools close.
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
from codescope.services.webhook_dispatcher import WebhookDispatcher
from codescope.services.webhook_worker import WebhookWorker, WorkerConfig

if TYPE_CHECKING:
    from codescope.config import Settings

logger = get_logger(__name__)


def build_worker(settings: Settings) -> WebhookWorker:
    """Wire the worker from settings. Caller inits DB/Redis first."""
    if engine_mod._session_factory is None:  # noqa: SLF001 - engine singleton check
        raise RuntimeError("database not initialised; call init_database(settings) first")
    from codescope.integrations.github_app import get_github_app_token_service

    token_service = get_github_app_token_service()
    # Task 4: AI review is settings-gated. When enabled but the provider
    # is not configured, reviews are skipped with a warning instead of
    # failing every webhook receipt.
    review_service = None
    if settings.ai_review_enabled:
        try:
            from codescope.ai.providers import build_provider
            from codescope.services.pull_request_reviews import PullRequestReviewService

            review_service = PullRequestReviewService(
                build_provider(settings),
                max_files=settings.ai_max_files_per_review,
                max_diff_chars=settings.ai_max_diff_chars,
                max_patch_chars_per_file=settings.ai_max_patch_chars_per_file,
            )
        except Exception as exc:  # noqa: BLE001 - fail-open to metadata-only
            logger.warning(
                "ai.review_disabled_provider_unavailable",
                error_type=type(exc).__name__,
            )
    dispatcher = WebhookDispatcher(token_service, pr_review_service=review_service)
    return WebhookWorker(engine_mod._session_factory, dispatcher, WorkerConfig.from_settings(settings))  # noqa: SLF001


async def _run(settings: Settings, *, once: bool) -> None:
    configure_logging(settings.log_level, settings.log_format)
    init_database(settings)
    init_redis(settings)
    try:
        worker = build_worker(settings)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, worker.request_stop)
            except (NotImplementedError, RuntimeError):
                pass  # non-Unix fallback: Ctrl-C via KeyboardInterrupt below

        logger.info(
            "github.webhook_worker_process_started",
            worker_id=worker.worker_id,
            once=once,
        )
        if once:
            processed = await worker.run_once()
            logger.info("github.webhook_worker_once_complete", processed=processed)
            return
        await worker.run_forever()
    except KeyboardInterrupt:
        logger.info("github.webhook_worker_interrupted")
    finally:
        await close_redis()
        await close_database()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CodeScope GitHub webhook processing worker")
    parser.add_argument("--once", action="store_true", help="process one batch and exit")
    args = parser.parse_args(argv)

    from codescope.config import get_settings

    settings = get_settings()
    if not settings.webhook_worker_enabled and not args.once:
        print(
            "WEBHOOK_WORKER_ENABLED is false; refusing to start the poll loop. "
            "Set WEBHOOK_WORKER_ENABLED=true or pass --once.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    asyncio.run(_run(settings, once=args.once))


if __name__ == "__main__":
    main()
