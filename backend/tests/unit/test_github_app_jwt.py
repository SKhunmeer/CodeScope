"""Unit tests for GitHub App JWT generation (RS256, generated keys)."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from codescope.integrations.github_app.errors import GitHubAppConfigError
from codescope.integrations.github_app.jwt_generator import (
    GitHubAppJwtConfig,
    mint_github_app_jwt,
)


@pytest.fixture(scope="module")
def rsa_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


@pytest.fixture(scope="module")
def rsa_public_pem(rsa_key_pem: str) -> str:
    key = serialization.load_pem_private_key(rsa_key_pem.encode("utf-8"), password=None)
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def test_valid_rs256_signature_and_claims(rsa_key_pem: str, rsa_public_pem: str) -> None:
    before = int(time.time())
    token = mint_github_app_jwt(GitHubAppJwtConfig(app_id="12345", private_key_pem=rsa_key_pem))
    after = int(time.time())
    claims = jwt.decode(token, rsa_public_pem, algorithms=["RS256"], options={"verify_exp": False})
    assert claims["iss"] == "12345"
    assert before - 61 <= claims["iat"] <= after
    assert claims["exp"] > claims["iat"]
    assert claims["exp"] - claims["iat"] <= 10 * 60


def test_expiration_is_enforced(rsa_key_pem: str, rsa_public_pem: str) -> None:
    token = mint_github_app_jwt(GitHubAppJwtConfig(app_id="12345", private_key_pem=rsa_key_pem, ttl_seconds=0))
    # ttl clamped to minimum 60s: still valid now, claims consistent.
    claims = jwt.decode(token, rsa_public_pem, algorithms=["RS256"])
    assert claims["exp"] - claims["iat"] >= 60


def test_ttl_capped_at_github_maximum(rsa_key_pem: str, rsa_public_pem: str) -> None:
    token = mint_github_app_jwt(GitHubAppJwtConfig(app_id="12345", private_key_pem=rsa_key_pem, ttl_seconds=99999))
    claims = jwt.decode(token, rsa_public_pem, algorithms=["RS256"], options={"verify_exp": False})
    assert claims["exp"] - claims["iat"] <= 10 * 60 + 61  # iat is backdated 60s


def test_invalid_private_key_rejected() -> None:
    with pytest.raises(GitHubAppConfigError):
        mint_github_app_jwt(GitHubAppJwtConfig(app_id="12345", private_key_pem="not-a-key"))


def test_non_rsa_key_rejected() -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    ec_key = ec.generate_private_key(ec.SECP256R1())
    pem = ec_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    with pytest.raises(GitHubAppConfigError):
        mint_github_app_jwt(GitHubAppJwtConfig(app_id="12345", private_key_pem=pem))


@pytest.mark.parametrize("bad_app_id", ["", "abc", "12a3", " 123"])
def test_invalid_app_id_rejected(bad_app_id: str, rsa_key_pem: str) -> None:
    with pytest.raises(GitHubAppConfigError):
        mint_github_app_jwt(GitHubAppJwtConfig(app_id=bad_app_id, private_key_pem=rsa_key_pem))
