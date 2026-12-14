"""Dashboard session authentication (Task 7).

Design (minimum secure option, no new dependency):
- Passwords: scrypt via stdlib hashlib, random per-user salt,
  constant-time verify. Plaintext never stored or logged.
- Session: HMAC-signed cookie value ``payload_b64.signature_b64``
  with user id and expiry inside the signed payload. The cookie is
  httpOnly, SameSite=Lax, and Secure when configured/production.
- CSRF: double-submit token cookie (readable by JS) required as an
  ``X-CSRF-Token`` header on state-changing POSTs (login, logout).
  All data endpoints are GET-only, so no other surface exists.
- Authorization is server-side on every request: the organization
  always comes from the user's active memberships, never from the
  browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_KEY_BYTES = 32


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    key = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_KEY_BYTES
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, n, r, p, salt_hex, key_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(key_hex)
        candidate = hashlib.scrypt(
            password.encode(),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SessionError(Exception):
    """Raised for any invalid or expired session token."""


def create_session_token(user_id: uuid.UUID, *, secret: str, ttl_seconds: int) -> str:
    payload = {"uid": str(user_id), "exp": int(time.time()) + ttl_seconds}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def read_session_token(token: str, *, secret: str) -> uuid.UUID:
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64d(sig)):
            raise SessionError("bad signature")
        payload = json.loads(_b64d(body))
        if int(payload["exp"]) < int(time.time()):
            raise SessionError("expired")
        return uuid.UUID(str(payload["uid"]))
    except SessionError:
        raise
    except Exception as exc:
        raise SessionError("invalid session") from exc


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def csrf_matches(cookie_value: str | None, header_value: str | None) -> bool:
    if not cookie_value or not header_value:
        return False
    return hmac.compare_digest(cookie_value, header_value)


__all__ = [
    "SessionError",
    "create_session_token",
    "csrf_matches",
    "hash_password",
    "new_csrf_token",
    "read_session_token",
    "verify_password",
]
