"""Unit tests: GitHub webhook HMAC-SHA256 signature verification."""

from __future__ import annotations

import pytest

from codescope.integrations.github.webhook_signature import (
    WebhookConfigError,
    WebhookSignatureError,
    compute_signature,
    verify_webhook_signature,
)

SECRET = "test-webhook-secret"
BODY = b'{"action":"created","installation":{"id":123}}'


def test_valid_signature_passes() -> None:
    verify_webhook_signature(SECRET, BODY, compute_signature(SECRET, BODY))


@pytest.mark.parametrize("secret", [None, "", "   "])
def test_missing_secret_fails_closed(secret) -> None:
    with pytest.raises(WebhookConfigError):
        verify_webhook_signature(secret, BODY, compute_signature(SECRET, BODY))


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "sha256=xyz",
        "sha1=" + "a" * 40,
        "a" * 64,
        compute_signature(SECRET, BODY).upper().replace("SHA256", "sha256"),
    ],
)
def test_missing_or_malformed_signature_rejected(header) -> None:
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(SECRET, BODY, header)


def test_wrong_signature_rejected() -> None:
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(SECRET, BODY, compute_signature("other-secret", BODY))


def test_signature_for_different_body_rejected() -> None:
    sig = compute_signature(SECRET, b'{"other":true}')
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(SECRET, BODY, sig)


def test_error_messages_do_not_leak_secret_or_signature() -> None:
    presented = compute_signature("wrong-secret", BODY)
    with pytest.raises(WebhookSignatureError) as excinfo:
        verify_webhook_signature(SECRET, BODY, presented)
    msg = str(excinfo.value)
    assert SECRET not in msg
    assert presented not in msg
