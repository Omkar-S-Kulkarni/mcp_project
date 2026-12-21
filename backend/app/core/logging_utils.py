"""Pure request-ID context variables and structured JSON log formatting helpers (no I/O)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from backend.app.core.security import redact_secrets

_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")

_REQUEST_ID_CTX: ContextVar[str | None] = ContextVar("twiggy_request_id", default=None)
_USER_ID_CTX: ContextVar[str | None] = ContextVar("twiggy_user_id", default=None)


def normalize_request_id(incoming: str | None) -> str:
    """Validate an incoming X-Request-Id header or generate a fresh request id."""
    if incoming is not None:
        stripped = incoming.strip()
        if _VALID_REQUEST_ID_RE.fullmatch(stripped):
            return stripped
    return f"req-{uuid4().hex[:16]}"


def get_request_id() -> str | None:
    """Return the active request id bound to the current async/thread context."""
    return _REQUEST_ID_CTX.get()


def set_request_id(request_id: str | None) -> Token[str | None]:
    """Bind a request id to the current context and return the reset token."""
    return _REQUEST_ID_CTX.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the previous request id using its ContextVar token."""
    _REQUEST_ID_CTX.reset(token)


def get_user_id() -> str | None:
    """Return the active user id bound to the current context, if authenticated."""
    return _USER_ID_CTX.get()


def set_user_id(user_id: str | None) -> Token[str | None]:
    """Bind the authenticated user id to the current context."""
    return _USER_ID_CTX.set(user_id)


def reset_user_id(token: Token[str | None]) -> None:
    """Restore the previous user id using its ContextVar token."""
    _USER_ID_CTX.reset(token)


def sanitize_log_value(value: Any, *, secrets_to_mask: Sequence[str] = ()) -> Any:
    """Recursively redact secrets/tokens and coerce non-JSON primitives cleanly."""
    if isinstance(value, str):
        return redact_secrets(value, secrets_to_mask)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {
            str(k): sanitize_log_value(v, secrets_to_mask=secrets_to_mask) for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_log_value(item, secrets_to_mask=secrets_to_mask) for item in value]
    return redact_secrets(str(value), secrets_to_mask)


def format_structured_log_record(
    *,
    level: str,
    logger_name: str,
    message: str,
    timestamp: datetime | None = None,
    request_id: str | None = None,
    user_id: str | None = None,
    extra: dict[str, Any] | None = None,
    secrets_to_mask: Sequence[str] = (),
) -> str:
    """Serialize one structured JSON log line with automatic secret redaction."""
    ts = (timestamp or datetime.now(UTC)).astimezone(UTC).isoformat()
    payload: dict[str, Any] = {
        "timestamp": ts,
        "level": level.upper(),
        "logger": logger_name,
        "message": redact_secrets(message, secrets_to_mask),
    }
    effective_rid = request_id if request_id is not None else get_request_id()
    effective_uid = user_id if user_id is not None else get_user_id()
    if effective_rid:
        payload["request_id"] = effective_rid
    if effective_uid:
        payload["user_id"] = effective_uid
    if extra:
        for key, val in extra.items():
            if key in {"timestamp", "level", "logger", "message"}:
                continue
            payload[key] = sanitize_log_value(val, secrets_to_mask=secrets_to_mask)
    return json.dumps(payload, separators=(",", ":"), default=str)
