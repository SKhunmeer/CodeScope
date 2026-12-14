"""GitHub webhook HMAC-SHA256 signature verification.

Verification fails closed: a missing secret is a configuration error in
every environment. There is no development bypass. Error messages never
contain the secret, the presented signature, or any header value.
"""

from __future__ import annotations

import hashlib
import hmac
import re

_SIGNATURE_RE = re.compile(r"^sha256=([0-9a-f]{64})$")


class WebhookConfigError(Exception):
    """The webhook secret is not configured. Maps to HTTP 500."""


class WebhookSignatureError(Exception):
    """The presented signature is malformed or does not match. Maps to HTTP 401."""


def compute_signature(secret: str, raw_body: bytes) -> str:
    """Return the expected ``sha256=<hex>`` value for the exact raw bytes."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str | None, raw_body: bytes, signature_header: str | None) -> None:
    """Verify the X-Hub-Signature-256 header against the exact raw body.

    Raises:
        WebhookConfigError: secret missing/empty (fail closed, all environments).
        WebhookSignatureError: header missing, malformed, or mismatched.
    """
    if secret is None or not secret.strip():
        raise WebhookConfigError("GitHub webhook secret is not configured")
    if signature_header is None:
        raise WebhookSignatureError("missing webhook signature")
    header = signature_header.strip()
    match = _SIGNATURE_RE.match(header)
    if match is None:
        raise WebhookSignatureError("malformed webhook signature")
    expected = compute_signature(secret, raw_body)
    if not hmac.compare_digest(expected, header):
        raise WebhookSignatureError("invalid webhook signature")
