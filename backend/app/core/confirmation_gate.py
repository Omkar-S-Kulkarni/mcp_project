"""Pure confirmation-gate reply classifier and preview expiry check (GUIDE §7, §10, no I/O)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from backend.app.core.conversation import detect_edit_intent
from backend.app.core.security import normalize_unicode_text

ConfirmationClassification = Literal["yes", "no", "edit", "unclear"]

_EXPLICIT_CANCEL_RE = re.compile(
    r"^\s*(?:cancel\s+kar\s+do|order\s+cancel\s+karo|rehne\s+do|mat\s+karo|band\s+karo)\s*[.!]?\s*$",
    re.IGNORECASE,
)

_EDIT_CUE_RE = re.compile(
    r"\b(?:but|except|instead|make\s+it|change|swap|replace|switch|remove|delete|drop|"
    r"add|increase|decrease|less|more|deliver\s+to|update\s+(?:the\s+)?address|"
    r"par|lekin|kar\s+do|badal\s+do|hata\s+do|nikal\s+do)\b",
    re.IGNORECASE,
)

_YES_RE = re.compile(
    r"^\s*(?:yes|y|yeah|yep|yup|confirm|confirmed|ok|okay|sure|go\s+ahead|"
    r"place\s+it|place\s+(?:my\s+|the\s+)?order|proceed|do\s+it|yes\s*,?\s*please|"
    r"confirm\s+high\s+value|haan|han|hanji|haanji|haan\s+ji|theek\s+hai(?:\s+karo)?|"
    r"bilkul|karo)\s*[.!]?\s*$",
    re.IGNORECASE,
)

_NO_RE = re.compile(
    r"^\s*(?:(?:no|n|nope|nah|na|nahi)\s*,?\s*)?"
    r"(?:no|n|nope|nah|na|cancel(?:\s+(?:it|the\s+order|order))?|abort|stop|"
    r"never\s*mind|don'?t|do\s+not|not\s+now|decline|reject|"
    r"nahi|mat|mat\s+karo|rehne\s+do|band\s+karo)\s*[.!]?\s*$",
    re.IGNORECASE,
)


def classify_confirmation_reply(text: str) -> ConfirmationClassification:
    """Classify a user reply while an order preview is awaiting confirmation.

    Returns one of: ``yes``, ``no``, ``edit``, ``unclear``.
    Edits such as ``"yes but make it two"`` or ``"haan lekin do kar do"`` are
    always classified as ``edit``, never ``yes``.
    """
    stripped = normalize_unicode_text(text).strip()
    if not stripped:
        return "unclear"

    if _EXPLICIT_CANCEL_RE.match(stripped):
        return "no"

    if detect_edit_intent(stripped) is not None or _EDIT_CUE_RE.search(stripped):
        return "edit"

    if _NO_RE.match(stripped):
        return "no"

    if _YES_RE.match(stripped):
        return "yes"

    return "unclear"


def is_preview_expired(
    preview: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
) -> bool:
    """Return True when a preview's ``expires_at`` timestamp has passed."""
    if not isinstance(preview, Mapping):
        return False
    raw_exp = preview.get("expires_at")
    if raw_exp is None:
        return False
    if isinstance(raw_exp, datetime):
        exp_dt = raw_exp
    elif isinstance(raw_exp, str):
        try:
            exp_dt = datetime.fromisoformat(raw_exp.replace("Z", "+00:00"))
        except ValueError:
            return False
    else:
        return False

    if exp_dt.tzinfo is None:
        exp_dt = exp_dt.replace(tzinfo=UTC)
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return exp_dt <= current
