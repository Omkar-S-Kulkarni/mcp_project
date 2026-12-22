"""Pure time-aware preference memory ranking ('your usual') without database or network I/O."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

MealWindow = Literal["breakfast", "lunch", "snacks", "dinner"]
_IST = ZoneInfo("Asia/Kolkata")


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def meal_window_for_time(now: datetime) -> MealWindow:
    """Map a timestamp to its IST meal window."""
    ist_dt = _ensure_utc(now).astimezone(_IST)
    hour = ist_dt.hour
    if 5 <= hour < 12:
        return "breakfast"
    if 12 <= hour < 17:
        return "lunch"
    if 17 <= hour < 20:
        return "snacks"
    return "dinner"


@dataclass(frozen=True)
class HistoricalOrderItem:
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise: int


@dataclass(frozen=True)
class HistoricalOrderRecord:
    order_id: str
    restaurant_id: str
    restaurant_name: str
    placed_at: datetime
    status: str
    items: tuple[HistoricalOrderItem, ...]


@dataclass(frozen=True)
class RankedUsualCandidate:
    restaurant_id: str
    restaurant_name: str
    items: tuple[HistoricalOrderItem, ...]
    order_count: int
    same_window_count: int
    matched_meal_window: MealWindow
    last_ordered_at: datetime
    total_paise: int


def rank_usual_candidates(
    orders: list[HistoricalOrderRecord],
    *,
    now: datetime,
    cleared_at: datetime | None = None,
    min_orders: int = 2,
) -> list[RankedUsualCandidate]:
    """Group and rank safe, valid past orders for 'your usual' suggestions.

    Requires at least ``min_orders`` non-cancelled orders after ``cleared_at``.
    Orders in the current IST meal window are prioritized.
    """
    current_window = meal_window_for_time(now)
    cleared_utc = _ensure_utc(cleared_at) if cleared_at is not None else None

    eligible: list[HistoricalOrderRecord] = []
    for order in orders:
        if order.status == "CANCELLED" or not order.items:
            continue
        placed_utc = _ensure_utc(order.placed_at)
        if cleared_utc is not None and placed_utc <= cleared_utc:
            continue
        eligible.append(order)

    if len(eligible) < min_orders:
        return []

    grouped: dict[tuple[str, tuple[str, ...]], list[HistoricalOrderRecord]] = defaultdict(list)
    for order in eligible:
        sig = tuple(sorted(item.dish_id for item in order.items))
        grouped[(order.restaurant_id, sig)].append(order)

    candidates: list[RankedUsualCandidate] = []
    for (rest_id, _sig), group in grouped.items():
        group_sorted = sorted(group, key=lambda o: _ensure_utc(o.placed_at), reverse=True)
        latest = group_sorted[0]
        same_window_count = sum(
            1 for o in group_sorted if meal_window_for_time(o.placed_at) == current_window
        )
        total_paise = sum(item.unit_price_paise * item.quantity for item in latest.items)
        candidates.append(
            RankedUsualCandidate(
                restaurant_id=rest_id,
                restaurant_name=latest.restaurant_name,
                items=latest.items,
                order_count=len(group_sorted),
                same_window_count=same_window_count,
                matched_meal_window=current_window,
                last_ordered_at=_ensure_utc(latest.placed_at),
                total_paise=total_paise,
            )
        )

    candidates.sort(
        key=lambda c: (
            1 if c.same_window_count > 0 else 0,
            c.same_window_count,
            c.order_count,
            c.last_ordered_at.timestamp(),
        ),
        reverse=True,
    )
    return candidates
