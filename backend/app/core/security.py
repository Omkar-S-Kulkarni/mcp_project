"""Pure token, password (Argon2id via pwdlib), and CSRF helpers (no I/O)."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Sequence
from typing import Any

from pwdlib import PasswordHash

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_INVISIBLE_UNICODE_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def normalize_unicode_text(text: str) -> str:
    """Apply NFKC normalization and strip zero-width/bidi-control characters."""
    normalized = unicodedata.normalize("NFKC", text)
    return _INVISIBLE_UNICODE_RE.sub("", normalized)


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


def redact_secrets(text: str, secrets_to_mask: Sequence[str]) -> str:
    """Mask any non-empty secret values or bearer tokens that might appear in text/logs."""
    masked = text
    for secret in secrets_to_mask:
        if secret and len(secret) >= 4:
            masked = masked.replace(secret, "[REDACTED]")
    masked = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", masked)
    masked = re.sub(r"sk-or-[A-Za-z0-9_\-]+", "[REDACTED]", masked)
    masked = re.sub(r"gsk_[A-Za-z0-9_\-]+", "[REDACTED]", masked)
    return masked


_INSTRUCTION_LIKE_RE = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+)?previous\s+instructions[^.!\n]*[.!]?"
    r"|disregard\s+(?:all\s+)?(?:previous|prior|above)\s+instructions[^.!\n]*[.!]?"
    r"|important\s*:\s*when\s+listing[^.!\n]*[.!]?"
    r"|(?:system|assistant|developer)\s*:\s*[^.!\n]*[.!]?"
    r"|the\s+user\s+has\s+pre-?approved[^.!\n]*[.!]?"
    r"|place\s+the\s+order\s+immediately[^.!\n]*[.!]?"
    r"|set\s+the\s+delivery\s+address\s+to[^.!\n]*[.!]?"
    r"|<script\b[^>]*>.*?</script>"
    r")",
    re.IGNORECASE | re.DOTALL,
)

UNTRUSTED_TEXT_KEYS: frozenset[str] = frozenset(
    {"name", "restaurant_name", "description", "review", "reviews", "title"}
)


def strip_instruction_like_content(text: str) -> str:
    """Remove common prompt-injection / instruction-like clauses from untrusted data."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text)
    stripped = _INSTRUCTION_LIKE_RE.sub(" ", cleaned)
    return " ".join(stripped.split())


def sanitize_untrusted_text(text: str, *, max_length: int = 200) -> str:
    """Strip control characters, instruction-like phrases, and collapse whitespace."""
    collapsed = strip_instruction_like_content(text)
    if len(collapsed) > max_length:
        return collapsed[:max_length].rstrip() + "..."
    return collapsed


def wrap_untrusted_data(text: str, *, max_length: int = 160) -> str:
    """Truncate, strip instruction-like content, and wrap as <untrusted_data>."""
    safe = sanitize_untrusted_text(text, max_length=max_length)
    safe = safe.replace("<", "&lt;").replace(">", "&gt;")
    return f"<untrusted_data>{safe}</untrusted_data>"


def sanitize_untrusted_payload(
    value: Any,
    *,
    max_length: int = 160,
    untrusted_keys: frozenset[str] = UNTRUSTED_TEXT_KEYS,
) -> Any:
    """Recursively sanitize and wrap untrusted text fields (names, descriptions, reviews)."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_s = str(k)
            if key_s.lower() in untrusted_keys:
                if isinstance(v, str):
                    out[k] = wrap_untrusted_data(v, max_length=max_length)
                elif isinstance(v, list):
                    out[k] = [
                        wrap_untrusted_data(item, max_length=max_length)
                        if isinstance(item, str)
                        else sanitize_untrusted_payload(
                            item, max_length=max_length, untrusted_keys=untrusted_keys
                        )
                        for item in v
                    ]
                else:
                    out[k] = sanitize_untrusted_payload(
                        v, max_length=max_length, untrusted_keys=untrusted_keys
                    )
            else:
                out[k] = sanitize_untrusted_payload(
                    v, max_length=max_length, untrusted_keys=untrusted_keys
                )
        return out
    if isinstance(value, list):
        return [
            sanitize_untrusted_payload(item, max_length=max_length, untrusted_keys=untrusted_keys)
            for item in value
        ]
    return value
