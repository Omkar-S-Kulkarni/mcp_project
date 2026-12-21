"""Shared injectable clock dependency for FastAPI routes (defaults to UTC now)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime


def get_clock() -> Callable[[], datetime]:
    """Return a callable producing the current timezone-aware UTC datetime."""
    return lambda: datetime.now(UTC)
