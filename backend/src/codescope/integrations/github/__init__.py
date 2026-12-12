"""GitHub API client package (installation-scoped calls)."""

from __future__ import annotations

from codescope.integrations.github.api_client import (
    GitHubInstallationClient,
    GitHubInstallationDetails,
    GitHubRepositoryData,
)

__all__ = [
    "GitHubInstallationClient",
    "GitHubInstallationDetails",
    "GitHubRepositoryData",
]
