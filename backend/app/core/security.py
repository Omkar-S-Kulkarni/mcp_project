"""Pure token generation and hashing helpers (no I/O)."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def generate_raw_token() -> str:
    """Generate a cryptographically random URL-safe bearer token."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str, pepper: str = "") -> str:
    """Hash a bearer token with HMAC-SHA256 so raw tokens are never stored."""
    key = pepper.encode("utf-8")
    msg = raw_token.encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str, pepper: str = "") -> bool:
    """Constant-time comparison of a bearer token against its stored hash."""
    computed = hash_token(raw_token, pepper=pepper)
    return hmac.compare_digest(computed, expected_hash)
