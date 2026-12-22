"""Lightweight thread-safe TTL cache for read-heavy catalog and MCP tool metadata."""

from __future__ import annotations

import threading
import time


class TTLCache[T]:
    """Simple thread-safe in-memory TTL cache."""

    def __init__(self, *, ttl_seconds: float = 10.0, max_entries: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, T]] = {}

    def get(self, key: str) -> T | None:
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires_at, value = item
            if now >= expires_at:
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: str, value: T) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._data) >= self.max_entries and key not in self._data:
                oldest_key = next(iter(self._data))
                self._data.pop(oldest_key, None)
            self._data[key] = (now + self.ttl_seconds, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
