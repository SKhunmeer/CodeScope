"""Errors for background webhook receipt processing (Task 3.4).

The dispatcher raises these (or returns an ignored outcome); the worker
maps them to receipt status:

- ``UnsupportedEventError`` -> IGNORED, never retried.
- ``UnknownInstallationError`` -> IGNORED (no trusted installation row;
  no organization operation is attempted), never retried.
- ``PermanentProcessingError`` -> FAILED, never retried.
- ``TransientProcessingError`` -> RETRY with backoff, or FAILED when the
  attempt budget is exhausted.

Messages are short and sanitized by the worker before storage. They
must never contain secrets, signatures, tokens, or payload dumps.
"""

from __future__ import annotations


class UnsupportedEventError(ValueError):
    """No handler exists for this event/action yet. Maps to IGNORED."""

    def __init__(self, reason: str = "unsupported_event") -> None:
        super().__init__(reason)
        self.reason = reason


class UnknownInstallationError(ValueError):
    """No trusted installation row exists for the payload's GitHub ID."""

    def __init__(self, reason: str = "unknown_installation") -> None:
        super().__init__(reason)
        self.reason = reason


class UnknownRepositoryError(ValueError):
    """No trusted repository row exists for the payload's GitHub ID.

    Maps to IGNORED like an unknown installation: the event belongs
    to a repository this deployment has not synced (or has since
    deactivated), so no tenant operation is attempted.
    """

    def __init__(self, reason: str = "unknown_repository") -> None:
        super().__init__(reason)
        self.reason = reason


class PermanentProcessingError(ValueError):
    """The event can never succeed as-is (invalid payload, ownership
    conflict, auth/config failure). Maps to FAILED without retry."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class TransientProcessingError(RuntimeError):
    """A retryable failure (GitHub transient/rate limit, DB outage).

    ``retry_after_seconds`` carries a provider hint (e.g. GitHub
    ``Retry-After``) when one was supplied; the worker caps it at the
    configured maximum delay.
    """

    def __init__(self, reason: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds
