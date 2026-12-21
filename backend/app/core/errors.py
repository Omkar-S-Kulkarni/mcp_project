"""Stable domain error codes shared by REST and MCP layers (GUIDE §9)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AppError(Exception):
    code: str
    message: str
    status_code: int = 400
    fix_hint: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.fix_hint:
            payload["fix_hint"] = self.fix_hint
        if self.details:
            payload["details"] = self.details
        return payload
