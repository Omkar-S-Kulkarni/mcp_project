"""Typed domain errors and canonical error payload shared by REST API and MCP tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def build_error_payload(
    *,
    code: str,
    message: str,
    fix_hint: str | None = None,
    details: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Build the single canonical error JSON object used across REST and MCP."""
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
    }
    if fix_hint:
        payload["fix_hint"] = fix_hint
    if details:
        payload["details"] = details
    if request_id:
        payload["request_id"] = request_id
    return payload


@dataclass
class AppError(Exception):
    """Structured error carrying HTTP status, canonical code, and remediation hint."""

    code: str
    message: str
    status_code: int = 400
    fix_hint: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)

    def to_payload(self, *, request_id: str | None = None) -> dict[str, Any]:
        return build_error_payload(
            code=self.code,
            message=self.message,
            fix_hint=self.fix_hint,
            details=self.details,
            request_id=request_id,
        )
