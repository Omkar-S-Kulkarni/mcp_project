"""Pure conversation reference resolution, cart-edit detection, and history summarization (no I/O)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

_WORD_QTY: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "paanch": 5,
}

_ORDINALS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\b(?:the\s+)?(?:first|1st)(?:\s+one|\s+dish|\s+option)?\b", re.I), 0),
    (re.compile(r"\b(?:the\s+)?(?:second|2nd)(?:\s+one|\s+dish|\s+option)?\b", re.I), 1),
    (re.compile(r"\b(?:the\s+)?(?:third|3rd)(?:\s+one|\s+dish|\s+option)?\b", re.I), 2),
    (re.compile(r"\b(?:the\s+)?(?:fourth|4th)(?:\s+one|\s+dish|\s+option)?\b", re.I), 3),
    (re.compile(r"\b(?:the\s+)?(?:fifth|5th)(?:\s+one|\s+dish|\s+option)?\b", re.I), 4),
    (re.compile(r"\b(?:the\s+)?last(?:\s+one|\s+dish|\s+option)?\b", re.I), -1),
)

_PRONOUN_RE = re.compile(r"\b(?:it|that|that\s+one|this\s+one|that\s+dish)\b", re.I)

_START_OVER_RE = re.compile(
    r"\b(?:start\s+over|clear\s+(?:the\s+)?cart|reset\s+(?:the\s+)?cart|empty\s+(?:my\s+)?cart|"
    r"cancel\s+draft|begin\s+again|cart\s+khali\s+karo|shuru\s+se)\b",
    re.I,
)
_SAME_AGAIN_RE = re.compile(
    r"\b(?:same\s+again|order\s+(?:the\s+)?same\s+again|repeat\s+(?:my\s+)?last\s+order|"
    r"reorder\s+(?:my\s+)?last\s+order|my\s+usual|wahi\s+wala|phir\s+se\s+mangwa)\b",
    re.I,
)
_CHANGE_ADDR_RE = re.compile(
    r"\b(?:change\s+(?:the\s+|delivery\s+)?address\s+to|deliver\s+to|send\s+(?:it\s+)?to|update\s+(?:the\s+|delivery\s+)?address\s+to|use\s+address|address\s+badal\s+do)\s+(.+?)\s*[.!?]*$",
    re.I,
)
_MAKE_IT_QTY_RE = re.compile(
    r"(?:\b(?:make\s+it|make\s+that|change\s+quantity\s+to|set\s+quantity\s+to|quantity\s+to)\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|paanch)\b|"
    r"\b(\d{1,2}|ek|do|teen|char|paanch|one|two|three|four|five)\s+kar\s+do\b)",
    re.I,
)
_REMOVE_RE = re.compile(
    r"(?:\b(?:remove|delete|drop|take\s+off)\s+(.+?)\s*[.!?]*$|^\s*(.+?)\s+(?:hata\s+do|nikal\s+do)\s*[.!?]*$)",
    re.I,
)
_SWAP_RE = re.compile(
    r"\b(?:swap|replace|switch)\s+(.+?)\s+(?:for|with|to)\s+(.+?)\s*[.!?]*$",
    re.I,
)
_ADD_REF_RE = re.compile(
    r"\b(?:add|get|order|pick|choose|take|i(?:'ll|\s+will)?\s+(?:have|take|get))\s+((?:the\s+)?(?:first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last)(?:\s+one|\s+dish|\s+option)?|it|that\s+one)\b",
    re.I,
)


@dataclass(frozen=True)
class EditIntent:
    action: Literal[
        "start_over",
        "same_again",
        "change_address",
        "set_quantity",
        "remove",
        "swap",
        "add_ref",
    ]
    target_text: str | None = None
    replacement_text: str | None = None
    quantity: int | None = None
    address: str | None = None


def _parse_qty_token(tok: str) -> int | None:
    cleaned = tok.strip().lower()
    if cleaned.isdigit():
        val = int(cleaned)
        return val if 1 <= val <= 50 else None
    return _WORD_QTY.get(cleaned)


def detect_edit_intent(text: str) -> EditIntent | None:
    """Detect deterministic conversation edit or reference-action intents."""
    stripped = text.strip()
    if not stripped:
        return None

    if _START_OVER_RE.search(stripped):
        return EditIntent(action="start_over")

    if _SAME_AGAIN_RE.search(stripped):
        return EditIntent(action="same_again")

    addr_m = _CHANGE_ADDR_RE.search(stripped)
    if addr_m:
        addr = addr_m.group(1).strip()
        if addr:
            return EditIntent(action="change_address", address=addr)

    swap_m = _SWAP_RE.search(stripped)
    if swap_m:
        return EditIntent(
            action="swap",
            target_text=swap_m.group(1).strip(),
            replacement_text=swap_m.group(2).strip(),
        )

    qty_m = _MAKE_IT_QTY_RE.search(stripped)
    if qty_m:
        raw_qty = qty_m.group(1) or qty_m.group(2)
        qty = _parse_qty_token(raw_qty) if raw_qty else None
        if qty is not None:
            return EditIntent(action="set_quantity", target_text="it", quantity=qty)

    rem_m = _REMOVE_RE.search(stripped)
    if rem_m:
        raw_target = rem_m.group(1) or rem_m.group(2)
        target = raw_target.strip() if raw_target else ""
        if target:
            return EditIntent(action="remove", target_text=target)

    add_m = _ADD_REF_RE.search(stripped)
    if add_m:
        return EditIntent(action="add_ref", target_text=add_m.group(1).strip())

    return None


def resolve_dish_reference(
    target_text: str,
    *,
    last_search_dishes: Sequence[dict[str, Any]],
    cart_items: Sequence[dict[str, Any]],
    active_dish_id: str | None = None,
) -> dict[str, Any] | None:
    """Resolve 'the second one', 'it', or a dish name fragment against recent search/cart items."""
    query = target_text.strip().lower()
    if not query:
        return None

    # 1. Explicit ordinal against last_search_dishes
    for pat, idx in _ORDINALS:
        if pat.search(query):
            if not last_search_dishes:
                return None
            if idx == -1:
                return dict(last_search_dishes[-1])
            if 0 <= idx < len(last_search_dishes):
                return dict(last_search_dishes[idx])
            return None

    # 2. Pronoun ('it', 'that one', etc.)
    if _PRONOUN_RE.fullmatch(query) or query in ("it", "that", "this"):
        if active_dish_id:
            for item in cart_items:
                if item.get("dish_id") == active_dish_id:
                    return {
                        "id": item["dish_id"],
                        "name": item.get("name", ""),
                        "quantity": item.get("quantity", 1),
                    }
            for dish in last_search_dishes:
                if dish.get("id") == active_dish_id:
                    return dict(dish)
        if cart_items:
            last_cart = cart_items[-1]
            return {
                "id": last_cart["dish_id"],
                "name": last_cart.get("name", ""),
                "quantity": last_cart.get("quantity", 1),
            }
        if last_search_dishes:
            return dict(last_search_dishes[0])
        return None

    # 3. Name fragment match in cart_items first, then last_search_dishes
    cleaned_q = re.sub(r"^(?:the|a|an|my)\s+", "", query).strip()
    if cleaned_q:
        for item in cart_items:
            name = str(item.get("name") or "").lower()
            if cleaned_q in name:
                return {
                    "id": item["dish_id"],
                    "name": item.get("name", ""),
                    "quantity": item.get("quantity", 1),
                }
        for dish in last_search_dishes:
            name = str(dish.get("name") or "").lower()
            if cleaned_q in name:
                return dict(dish)
    return None


def summarize_conversation_history(
    messages: Sequence[BaseMessage],
    *,
    max_recent_messages: int = 8,
    max_summary_chars: int = 900,
) -> tuple[str | None, list[BaseMessage]]:
    """Summarize older turns when history grows long, keeping recent turns verbatim."""
    msg_list = list(messages)
    if len(msg_list) <= max_recent_messages:
        return None, msg_list

    split_idx = len(msg_list) - max_recent_messages
    # Align split to a HumanMessage boundary so ToolMessages stay paired with their AIMessage.
    while split_idx > 0 and isinstance(msg_list[split_idx], ToolMessage):
        split_idx -= 1
    if split_idx <= 0:
        return None, msg_list

    older = msg_list[:split_idx]
    recent = msg_list[split_idx:]

    snippets: list[str] = []
    for msg in older:
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            snippets.append(f"User: {msg.content.strip()[:120]}")
        elif isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            snippets.append(f"Genie: {msg.content.strip()[:120]}")

    if not snippets:
        return None, recent

    joined = " | ".join(snippets)
    if len(joined) > max_summary_chars:
        joined = joined[: max_summary_chars - 3].rstrip() + "..."
    return f"Earlier conversation summary ({len(older)} messages): {joined}", recent
