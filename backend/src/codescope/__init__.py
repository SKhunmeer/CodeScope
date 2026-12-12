"""CodeScope — AI-powered GitHub Pull Request Review Engine."""

from __future__ import annotations


def main() -> None:
    """Console entry point (`codescope` command / `python -m codescope`)."""
    import uvicorn

    from codescope.api.app import build_app
    from codescope.config import get_settings

    settings = get_settings()
    uvicorn.run(
        build_app,
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        workers=settings.api_workers if settings.api_workers == 1 else 1,
        log_level=settings.log_level.lower(),
        timeout_graceful_shutdown=30,
    )


__all__ = ["main"]
