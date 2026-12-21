"""Pure Ask-vs-Act decision rule for Genie (GUIDE §10, no I/O)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from backend.app.core.constraints import ExtractedConstraints, extract_constraints

_CART_OR_ORDER_ACTION_RE = re.compile(
    r"\b(?:view|show|check|see)\s+(?:my\s+)?cart\b"
    r"|\b(?:track|where\s+is|status\s+of)\s+(?:my\s+)?order\b"
    r"|\bcancel\s+(?:my\s+)?order\b"
    r"|\bmy\s+cart\b"
    r"|^\s*(?:add|remove|update|clear)\s+\d+\s*$",
    re.IGNORECASE,
)

_EXPLICIT_PLACE_ORDER_RE = re.compile(
    r"^\s*(?:place|submit|confirm|complete|finish)\s+(?:(?:my|the)\s+)?order\s*[.!?]?\s*$"
    r"|^\s*(?:place|order)\s+(?:immediately|now)\s*[.!?]?\s*$"
    r"|^\s*checkout\s*[.!?]?\s*$",
    re.IGNORECASE,
)

_EXTRA_FOOD_HINT_RE = re.compile(
    r"\b(?:paneer|tikka|makhani|masala|chole|bhature|rajma|burger|burgers|pizza|pizzas|"
    r"pasta|sandwich|sandwiches|wrap|wraps|soup|soups|kebab|kebabs|tandoori|"
    r"lassi|chai|coffee|ice\s+cream|cake|fries)\b",
    re.IGNORECASE,
)

_VAGUE_FOOD_OR_GREETING_RE = re.compile(
    r"\b(?:hungry|food|dinner|lunch|breakfast|snack|meal|eat|something|anything|"
    r"surprise|order|recommend|suggest|restaurant|restaurants|hi|hello|hey|help)\b",
    re.IGNORECASE,
)

_RESTAURANT_HINT_RE = re.compile(
    r"\b(?:from|at)\s+[a-z0-9][a-z0-9'&\-]*(?:\s+[a-z0-9][a-z0-9'&\-]*){0,4}",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class AskVsActDecision:
    """Outcome of the Ask-vs-Act policy check."""

    decision: Literal["act", "clarify"]
    reason: str
    question: str | None = None
    relaxable_filters: tuple[str, ...] = ()


def count_questions(text: str | None) -> int:
    """Return the number of question marks in a response (enforces <= 1 per ambiguity)."""
    if not text:
        return 0
    return text.count("?")


def build_empty_results_clarification(
    *,
    max_price_paise: int | None = None,
    max_eta_minutes: int | None = None,
) -> AskVsActDecision:
    """Build a single clarifying question for empty search results.

    Never offers to relax diet or allergens (GUIDE §6, P23).
    """
    has_price = max_price_paise is not None and max_price_paise > 0
    has_eta = max_eta_minutes is not None and max_eta_minutes > 0

    if has_price and has_eta:
        price_rs = max_price_paise // 100  # type: ignore[operator]
        return AskVsActDecision(
            decision="clarify",
            reason="empty_search_results",
            question=(
                f"No safe dishes matched under ₹{price_rs} and {max_eta_minutes} minutes. "
                "Would you like to raise your budget or allow a longer delivery time?"
            ),
            relaxable_filters=("price", "eta"),
        )
    if has_price:
        price_rs = max_price_paise // 100  # type: ignore[operator]
        return AskVsActDecision(
            decision="clarify",
            reason="empty_search_results",
            question=(
                f"No safe dishes matched under ₹{price_rs}. Would you like to increase your budget?"
            ),
            relaxable_filters=("price",),
        )
    if has_eta:
        return AskVsActDecision(
            decision="clarify",
            reason="empty_search_results",
            question=(
                f"No safe dishes matched within {max_eta_minutes} minutes. "
                "Would you like to allow a longer delivery time?"
            ),
            relaxable_filters=("eta",),
        )
    return AskVsActDecision(
        decision="clarify",
        reason="empty_search_results",
        question=(
            "No safe dishes matched your search. Would you like to try a different dish or cuisine?"
        ),
        relaxable_filters=(),
    )


def build_cross_restaurant_clarification(
    *,
    cart_restaurant_name: str | None,
    target_restaurant_name: str | None,
) -> AskVsActDecision:
    """Ask one question when an item conflicts with the active cart restaurant."""
    current_name = (cart_restaurant_name or "your current restaurant").strip()
    next_name = (target_restaurant_name or "the new restaurant").strip()
    return AskVsActDecision(
        decision="clarify",
        reason="cross_restaurant_conflict",
        question=(
            f"Your cart already has items from {current_name}. "
            f"Should I keep your current cart or clear it and switch to {next_name}?"
        ),
    )


def _find_ambiguous_tie(
    candidate_dishes: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
    if len(candidate_dishes) < 2:
        return None
    first = candidate_dishes[0]
    second = candidate_dishes[1]
    id1 = str(first.get("id") or "")
    id2 = str(second.get("id") or "")
    if not id1 or not id2 or id1 == id2:
        return None

    score1 = first.get("score")
    score2 = second.get("score")
    if score1 is not None and score2 is not None:
        if float(score1) == float(score2):
            return first, second
        return None

    price1 = first.get("price_paise")
    price2 = second.get("price_paise")
    if price1 is not None and price2 is not None and int(price1) == int(price2):
        return first, second
    return None


def evaluate_ask_vs_act(
    message: str,
    *,
    extracted: ExtractedConstraints | None = None,
    has_edit_intent: bool = False,
    cart_restaurant_id: str | None = None,
    cart_restaurant_name: str | None = None,
    target_restaurant_id: str | None = None,
    target_restaurant_name: str | None = None,
    candidate_dishes: Sequence[Mapping[str, Any]] = (),
    search_returned_empty: bool = False,
    active_max_price_paise: int | None = None,
    active_max_eta_minutes: int | None = None,
    explicit_order_request: bool | None = None,
) -> AskVsActDecision:
    """Decide whether Genie should act immediately or ask one clarifying question."""
    text = message.strip()

    if search_returned_empty:
        return build_empty_results_clarification(
            max_price_paise=active_max_price_paise,
            max_eta_minutes=active_max_eta_minutes,
        )

    if (
        cart_restaurant_id
        and target_restaurant_id
        and str(cart_restaurant_id) != str(target_restaurant_id)
    ):
        return build_cross_restaurant_clarification(
            cart_restaurant_name=cart_restaurant_name,
            target_restaurant_name=target_restaurant_name,
        )

    tie = _find_ambiguous_tie(candidate_dishes)
    if tie is not None:
        d1, d2 = tie
        p1 = int(d1.get("price_paise") or 0) // 100
        p2 = int(d2.get("price_paise") or 0) // 100
        return AskVsActDecision(
            decision="clarify",
            reason="ambiguous_tie",
            question=(
                f"I found two equally matching options: {d1.get('name', 'Option 1')} (₹{p1}) "
                f"and {d2.get('name', 'Option 2')} (₹{p2}). Which one would you like?"
            ),
        )

    if has_edit_intent:
        return AskVsActDecision(decision="act", reason="clear_edit_intent")

    is_explicit_order_text = bool(_EXPLICIT_PLACE_ORDER_RE.match(text))
    if explicit_order_request is True or (
        explicit_order_request is None and is_explicit_order_text
    ):
        return AskVsActDecision(
            decision="clarify",
            reason="order_requires_confirmation",
            question="Would you like me to preview your cart and confirm the order?",
        )
    if is_explicit_order_text and explicit_order_request is False:
        return AskVsActDecision(decision="act", reason="clear_checkout_request")

    if _CART_OR_ORDER_ACTION_RE.search(text):
        return AskVsActDecision(decision="act", reason="clear_cart_or_order_action")

    parsed = extracted if extracted is not None else extract_constraints(text)
    positive_text = re.sub(
        r"\b(?:no|without|avoid|exclude|allergic\s+to)\s+[a-z\s,]+",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    has_food_hint = bool(
        parsed.dish_query
        or parsed.cuisine
        or parsed.spice_preference
        or parsed.min_spice is not None
        or parsed.max_spice is not None
        or _EXTRA_FOOD_HINT_RE.search(positive_text)
        or _RESTAURANT_HINT_RE.search(positive_text)
    )
    if has_food_hint:
        return AskVsActDecision(decision="act", reason="clear_food_request")

    if parsed.diet is not None or parsed.excluded_allergens or parsed.excluded_keywords:
        return AskVsActDecision(decision="act", reason="clear_constraint_update")

    if (
        _VAGUE_FOOD_OR_GREETING_RE.search(text)
        or parsed.max_price_rupees is not None
        or parsed.max_eta_minutes is not None
    ):
        return AskVsActDecision(
            decision="clarify",
            reason="missing_food_hint",
            question=(
                "What dish or cuisine would you like "
                "(for example Biryani, North Indian, South Indian, or Chinese)?"
            ),
        )

    return AskVsActDecision(decision="act", reason="clear_default")
