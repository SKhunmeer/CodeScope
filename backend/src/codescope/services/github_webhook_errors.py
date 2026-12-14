"""Errors for GitHub webhook ingestion.

Service-layer errors. The API layer maps them to HTTP statuses
(malformed payload -> 400, oversize body -> 413). Messages never
contain the webhook secret, the presented signature, or payload data
beyond what the caller already sent.
"""

from __future__ import annotations


class InvalidWebhookPayloadError(ValueError):
    """The request body is not a valid JSON object, or a required
    delivery header is missing or unusable. Maps to HTTP 400."""


class WebhookBodyTooLargeError(ValueError):
    """The request body exceeds the configured size limit. Maps to HTTP 413."""
