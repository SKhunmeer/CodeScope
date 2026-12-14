"""GitHub API client package (installation-scoped calls)."""

from __future__ import annotations

from codescope.integrations.github_app.errors import GitHubValidationError

from codescope.integrations.github.api_client import (
    GitHubInstallationClient,
    GitHubInstallationDetails,
    GitHubRepositoryData,
    GitHubReviewData,
    GitHubReviewCommentData,
    GitHubReviewCommentItem,
)
from codescope.integrations.github.webhook_signature import (
    WebhookConfigError,
    WebhookSignatureError,
    compute_signature,
    verify_webhook_signature,
)

__all__ = [
    "GitHubInstallationClient",
    "GitHubInstallationDetails",
    "GitHubRepositoryData",
    "WebhookConfigError",
    "WebhookSignatureError",
    "compute_signature",
    "verify_webhook_signature",
]
