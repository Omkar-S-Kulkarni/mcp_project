"""Pure Hinglish detection and style-matched reply helpers (no I/O)."""

from __future__ import annotations

import re

from backend.app.core.security import normalize_unicode_text

_HINGLISH_CUE_RE = re.compile(
    r"\b(?:"
    r"haan|hanji|haanji|nahi|bilkul|lekin|chahiye|mangwa(?:o|na)?|bhejo|"
    r"kar\s+do|karo|hata\s+do|nikal\s+do|badal\s+do|rehne\s+do|mat\s+karo|band\s+karo|"
    r"ke\s+andar|se\s+kam|tak|teekha|bina|bagair|jaldi|aur|mein|mera|mujhe|aaj|"
    r"wala|wali|theek\s+hai|shakahari|moongfali|anda|kaju|pyaaz|lehsun|"
    r"teen|char|paanch|wahi\s+wala|phir\s+se|khali\s+karo|shuru\s+se|do\s+kar\s+do|teen\s+kar\s+do"
    r")\b",
    re.IGNORECASE,
)


def is_hinglish(text: str) -> bool:
    """Return True when the user's message uses conversational Hinglish cues."""
    cleaned = normalize_unicode_text(text).strip()
    if not cleaned:
        return False
    return bool(_HINGLISH_CUE_RE.search(cleaned))
