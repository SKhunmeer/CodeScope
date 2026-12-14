"""Typed errors for GitHub App authentication flows (no credential leakage in messages)."""

from __future__ import annotations


class GitHubAppError(Exception):
    """Base error for GitHub App integration."""


class GitHubAppConfigError(GitHubAppError):
    """Invalid or missing GitHub App configuration."""


class GitHubAuthError(GitHubAppError):
    """Authentication/authorization failure (401/403). Permanent in practice."""


class GitHubInstallationNotFoundError(GitHubAppError):
    """Installation does not exist or is not accessible (404)."""


class GitHubRateLimitError(GitHubAppError):
    """Rate limited by GitHub (429 or 403 rate limit); may be retryable with guidance."""

    def __init__(self, message: str = "GitHub API rate limit exceeded", *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class GitHubTransientError(GitHubAppError):
    """Transient/network/server error that may be retried with bounds."""


class GitHubValidationError(GitHubAppError):
    """GitHub rejected the payload as invalid (422). Not safely retryable as-is."""
