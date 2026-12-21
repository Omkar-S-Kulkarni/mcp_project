"""Menu service applying checkDish safety filtering (shared by REST and MCP)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.commerce import is_restaurant_open_now
from backend.app.core.errors import AppError
from backend.app.core.safety import DishSafetyInput, SafetyConstraints, check_dish
from backend.app.db.models import Dish, Restaurant
from backend.app.schemas.menu import (
    DishOut,
    ExcludedDishOut,
    MenuResponse,
    SafetyViolationOut,
)


def get_menu(
    session: Session,
    restaurant_id: str,
    *,
    constraints: SafetyConstraints | None = None,
    safe_only: bool = True,
    now: datetime | None = None,
) -> MenuResponse:
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant '{restaurant_id}' not found.",
            status_code=404,
            fix_hint="Use search_restaurants to pick a valid restaurant id.",
        )

    settings = get_settings()
    current_time = now if now is not None else datetime.now(UTC)
    is_open_now, open_status_reason = is_restaurant_open_now(
        is_open_flag=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=current_time,
        timezone_name=settings.timezone,
    )

    dishes = session.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.rating.desc(), Dish.id.asc())
    ).all()

    items: list[DishOut] = []
    excluded: list[ExcludedDishOut] = []
    for dish in dishes:
        if constraints is not None:
            safety = check_dish(
                DishSafetyInput(
                    id=dish.id,
                    name=dish.name,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    allergens=dish.allergens,
                ),
                constraints,
            )
            violations = [
                SafetyViolationOut(code=v.code, reason=v.reason, detail=v.detail)
                for v in safety.violations
            ]
            is_safe = safety.ok
        else:
            violations = []
            is_safe = True

        if not is_safe:
            excluded.append(ExcludedDishOut(dish_id=dish.id, name=dish.name, violations=violations))
            if safe_only:
                continue

        items.append(
            DishOut(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=dish.allergens,
                price_paise=dish.price_paise,
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
                safe=is_safe,
                violations=violations,
            )
        )

    return MenuResponse(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        is_open=restaurant.is_open,
        is_open_now=is_open_now,
        open_status_reason=open_status_reason,
        open_hours=restaurant.open_hours,
        items=items,
        total_dishes=len(dishes),
        excluded_count=len(excluded),
        excluded=excluded,
    )
