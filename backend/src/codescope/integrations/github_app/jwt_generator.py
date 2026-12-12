"""Generate GitHub App JSON Web Tokens (RS256) for API authentication."""

from __future__ import annotations

import time
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from codescope.integrations.github_app.errors import GitHubAppConfigError


# GitHub documents a maximum JWT lifetime of 10 minutes for App auth; use a safe margin.
_DEFAULT_TTL_SECONDS = 9 * 60
_CLOCK_SKEW_SECONDS = 60


@dataclass(frozen=True, slots=True)
class GitHubAppJwtConfig:
    app_id: str
    private_key_pem: str
    ttl_seconds: int = _DEFAULT_TTL_SECONDS


def _load_rsa_private_key(pem: str) -> RSAPrivateKey:
    """Load and validate an RSA private key from PEM text. Never logs key material."""
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except Exception as exc:  # noqa: BLE001
        raise GitHubAppConfigError("Invalid GitHub App private key (PEM parse failed)") from exc
    if not isinstance(key, RSAPrivateKey):
        raise GitHubAppConfigError("GitHub App private key must be an RSA private key")
    return key


def mint_github_app_jwt(config: GitHubAppJwtConfig) -> str:
    """
    Mint a short-lived GitHub App JWT (RS256).

    `iat` is set slightly in the past to tolerate clock skew.
    Expiration is capped to GitHub's allowed window via ttl_seconds.
    """
    if not config.app_id or not config.app_id.isdigit():
        raise GitHubAppConfigError("GitHub App ID must be a numeric string")
    ttl = max(60, min(config.ttl_seconds, 10 * 60))
    key = _load_rsa_private_key(config.private_key_pem)
    now = int(time.time())
    payload = {
        "iat": now - _CLOCK_SKEW_SECONDS,
        "exp": now + ttl,
        "iss": config.app_id,
    }
    try:
        token = jwt.encode(payload, key, algorithm="RS256")
    except Exception as exc:  # noqa: BLE001
        raise GitHubAppConfigError("Failed to sign GitHub App JWT") from exc
    if isinstance(token, bytes):
        token = token.decode("ascii")
    return token