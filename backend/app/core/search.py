"""Pure search tokenization and explainable restaurant ranking (no I/O)."""

from __future__ import annotations

_DIET_FILLER_WORDS: frozenset[str] = frozenset(
    {"veg", "vegetarian", "jain", "nonveg", "non-veg", "egg", "dish", "food", "meal"}
)


def tokenize_dish_query(dish_query: str | None) -> tuple[str, ...]:
    """Split dish query into lowercase match tokens, dropping diet filler words."""
    if not dish_query or not dish_query.strip():
        return ()
    return tuple(tok for tok in dish_query.strip().lower().split() if tok not in _DIET_FILLER_WORDS)


def score_and_explain(
    *,
    rating: float,
    matching_count: int,
    best_eta_minutes: int | None,
    min_price_paise: int | None,
    has_dish_query: bool,
) -> tuple[float, str]:
    """Compute a deterministic, explainable relevance score and short reason string."""
    score = rating * 10.0
    parts: list[str] = [f"rating {rating:.1f}"]

    if has_dish_query and matching_count > 0:
        score += 15.0
        parts.append(f"{matching_count} safe match(es)")
    elif matching_count > 0:
        parts.append(f"{matching_count} safe dish(es)")

    if best_eta_minutes is not None:
        speed_bonus = max(0.0, (60 - best_eta_minutes) * 0.5)
        score += speed_bonus
        parts.append(f"ETA {best_eta_minutes}m")

    if min_price_paise is not None:
        min_rupees = min_price_paise / 100.0
        value_bonus = max(0.0, (500.0 - min_rupees) * 0.02)
        score += value_bonus
        parts.append(f"from ₹{min_rupees:.0f}")

    return round(score, 2), ", ".join(parts)
