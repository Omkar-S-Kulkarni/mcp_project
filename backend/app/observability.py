"""Structured JSON logging configuration for Twiggy Genie API and MCP server."""

from __future__ import annotations

import logging
import sys
from datetime import UTC, datetime
from typing import Any

from backend.app.config import get_settings
from backend.app.core.logging_utils import format_structured_log_record

_STANDARD_LOG_ATTRS = frozenset(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


def _active_secrets() -> tuple[str, ...]:
    return get_settings().secret_values()


class StructuredJsonFormatter(logging.Formatter):
    """Logging formatter emitting single-line structured JSON with secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        extra: dict[str, Any] = {}
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_ATTRS and not key.startswith("_"):
                extra[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            extra["exception_type"] = record.exc_info[0].__name__
            extra["exception"] = self.formatException(record.exc_info)

        ts = datetime.fromtimestamp(record.created, tz=UTC)
        return format_structured_log_record(
            level=record.levelname,
            logger_name=record.name,
            message=record.getMessage(),
            timestamp=ts,
            extra=extra or None,
            secrets_to_mask=_active_secrets(),
        )


def configure_logging(level: str | None = None) -> logging.Logger:
    """Attach StructuredJsonFormatter idempotently to the root 'twiggy' logger."""
    logger = logging.getLogger("twiggy")
    effective_level = (level or get_settings().log_level or "INFO").upper()
    logger.setLevel(effective_level)

    if not any(
        isinstance(getattr(h, "formatter", None), StructuredJsonFormatter) for h in logger.handlers
    ):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(StructuredJsonFormatter())
        logger.addHandler(handler)
    return logger


def get_app_logger(name: str = "twiggy") -> logging.Logger:
    """Return a child logger under 'twiggy', ensuring JSON logging is configured."""
    configure_logging()
    return logging.getLogger(name)
