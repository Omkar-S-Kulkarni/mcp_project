"""Preference memory service: computes safe, open, time-aware 'your usual' and clears it."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.commerce import is_restaurant_open_now
from backend.app.core.preferences import (
    HistoricalOrderItem,
    HistoricalOrderRecord,
    meal_window_for_time,
    rank_usual_candidates,
)
from backend.app.core.safety import (
    Diet,
    DishSafetyInput,
    SafetyConstraints,
    check_dish,
    normalize_allergens,
)
from backend.app.db.models import Dish, Order, Profile, Restaurant
from backend.app.schemas.profile import (
    PreferenceMemoryClearOut,
    PreferenceMemoryOut,
    UsualOrderItemOut,
    UsualOrderOut,
)
from backend.app.services.auth import AuthenticatedUser


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def get_usual_preference(
    session: Session,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> PreferenceMemoryOut:
    """Return a time-aware, safety-checked, open-hours-checked 'your usual' suggestion."""
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    window = meal_window_for_time(current)
    profile = session.scalar(select(Profile).where(Profile.user_id == user.user_id))
    if profile is None:
        return PreferenceMemoryOut(has_usual=False, meal_window=window, cleared_at=None)

    orders = list(
        session.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.user_id)
            .order_by(Order.placed_at.desc())
        ).all()
    )
    if not orders:
        return PreferenceMemoryOut(
            has_usual=False,
            meal_window=window,
            cleared_at=profile.preference_cleared_at,
        )

    rest_ids = {o.restaurant_id for o in orders}
    dish_ids = {item.dish_id for o in orders for item in o.items}
    restaurants = {
        r.id: r
        for r in session.scalars(select(Restaurant).where(Restaurant.id.in_(rest_ids))).all()
    }
    dishes = {d.id: d for d in session.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all()}

    history: list[HistoricalOrderRecord] = []
    for order in orders:
        rest = restaurants.get(order.restaurant_id)
        if rest is None:
            continue
        hist_items = tuple(
            HistoricalOrderItem(
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
            )
            for item in order.items
        )
        history.append(
            HistoricalOrderRecord(
                order_id=order.id,
                restaurant_id=order.restaurant_id,
                restaurant_name=rest.name,
                placed_at=order.placed_at,
                status=order.status,
                items=hist_items,
            )
        )

    candidates = rank_usual_candidates(
        history,
        now=current,
        cleared_at=profile.preference_cleared_at,
        min_orders=2,
    )
    user_diet: Diet = (
        profile.diet if profile.diet in ("veg", "jain", "eggetarian", "nonveg") else "veg"  # type: ignore[assignment]
    )
    user_allergens = normalize_allergens(profile.allergens or [])
    constraints = SafetyConstraints(diet=user_diet, allergens=user_allergens)

    for cand in candidates:
        rest = restaurants.get(cand.restaurant_id)
        if rest is None:
            continue
        open_ok, _ = is_restaurant_open_now(
            is_open_flag=rest.is_open,
            open_hours=rest.open_hours,
            now=current,
        )
        if not open_ok:
            continue

        all_safe = True
        fresh_items: list[UsualOrderItemOut] = []
        subtotal = 0
        for item in cand.items:
            dish = dishes.get(item.dish_id)
            if dish is None:
                all_safe = False
                break
            verdict = check_dish(
                DishSafetyInput(
                    id=dish.id,
                    name=dish.name,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    allergens=dish.allergens,
                ),
                constraints,
            )
            if not verdict.ok:
                all_safe = False
                break
            fresh_items.append(
                UsualOrderItemOut(
                    dish_id=dish.id,
                    dish_name=dish.name,
                    quantity=item.quantity,
                    unit_price_paise=dish.price_paise,
                )
            )
            subtotal += dish.price_paise * item.quantity

        if not all_safe or not fresh_items:
            continue

        reason = (
            f"Ordered {cand.same_window_count}x during {window}"
            if cand.same_window_count > 0
            else f"Ordered {cand.order_count}x previously"
        )
        return PreferenceMemoryOut(
            has_usual=True,
            meal_window=window,
            cleared_at=profile.preference_cleared_at,
            suggestion=UsualOrderOut(
                restaurant_id=cand.restaurant_id,
                restaurant_name=cand.restaurant_name,
                meal_window=window,
                order_count=cand.order_count,
                same_window_count=cand.same_window_count,
                last_ordered_at=cand.last_ordered_at,
                estimated_subtotal_paise=subtotal,
                items=fresh_items,
                reason=reason,
            ),
        )

    return PreferenceMemoryOut(
        has_usual=False,
        meal_window=window,
        cleared_at=profile.preference_cleared_at,
    )


def clear_usual_preference(
    session: Session,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> PreferenceMemoryClearOut:
    """Clear preference memory by setting preference_cleared_at = now."""
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    profile = session.scalar(select(Profile).where(Profile.user_id == user.user_id))
    if profile is not None:
        profile.preference_cleared_at = current
        session.commit()
    return PreferenceMemoryClearOut(cleared=True, cleared_at=current)
