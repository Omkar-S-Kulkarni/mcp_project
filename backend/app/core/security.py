"""Pure token, password (Argon2id via pwdlib), and CSRF helpers (no I/O)."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from pwdlib import PasswordHash

_PASSWORD_HASH = PasswordHash.recommended()
# Pre-computed once so unknown-email login checks still execute Argon2id work.
_DUMMY_PASSWORD_HASH: str = _PASSWORD_HASH.hash("twiggy-dummy-password-timing-guard")


def generate_raw_token() -> str:
    """Generate a cryptographically random URL-safe bearer/session token."""
    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    """Generate a cryptographically random CSRF double-submit token."""
    return secrets.token_urlsafe(32)


def verify_csrf_token(header_token: str | None, cookie_token: str | None) -> bool:
    """Constant-time validation of double-submit CSRF header vs cookie."""
    if not header_token or not cookie_token:
        return False
    return hmac.compare_digest(header_token, cookie_token)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id (pwdlib recommended defaults)."""
    return _PASSWORD_HASH.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Verify a password against an Argon2id hash (runs dummy verify if hash is missing)."""
    if not password_hash:
        try:
            _PASSWORD_HASH.verify(password, _DUMMY_PASSWORD_HASH)
        except Exception:
            return False
        return False
    try:
        return _PASSWORD_HASH.verify(password, password_hash)
    except Exception:
        return False


def hash_token(raw_token: str, pepper: str = "") -> str:
    """Hash a bearer/session token with HMAC-SHA256 so raw tokens are never stored."""
    key = pepper.encode("utf-8")
    msg = raw_token.encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str, pepper: str = "") -> bool:
    """Constant-time comparison of a bearer/session token against its stored hash."""
    computed = hash_token(raw_token, pepper=pepper)
    return hmac.compare_digest(computed, expected_hash)
