"""Restaurant query service (shared by REST and MCP layers)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.core.safety import DishSafetyInput, SafetyConstraints, check_dish
from backend.app.db.models import Dish, Restaurant
from backend.app.schemas.restaurant import RestaurantListResponse, RestaurantOut


def list_restaurants(
    session: Session,
    *,
    q: str | None = None,
    city: str | None = None,
    limit: int = 50,
    offset: int = 0,
    constraints: SafetyConstraints | None = None,
) -> RestaurantListResponse:
    """List restaurants with optional case-insensitive text, city, and safety filters.

    When constraints are supplied (authenticated requests), restaurants with zero safe
    dishes under checkDish are excluded.
    """
    stmt = select(Restaurant)

    if city and city.strip():
        stmt = stmt.where(func.lower(Restaurant.city) == city.strip().lower())

    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Restaurant.name).like(term),
                func.lower(Restaurant.cuisine).like(term),
                func.lower(Restaurant.description).like(term),
            )
        )

    ordered_rows = list(
        session.scalars(stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())).all()
    )

    if constraints is not None:
        safe_rows: list[Restaurant] = []
        for rest in ordered_rows:
            dishes = session.scalars(select(Dish).where(Dish.restaurant_id == rest.id)).all()
            if any(
                check_dish(
                    DishSafetyInput(
                        id=d.id,
                        name=d.name,
                        veg_type=d.veg_type,
                        jain_friendly=d.jain_friendly,
                        allergens=d.allergens,
                    ),
                    constraints,
                ).ok
                for d in dishes
            ):
                safe_rows.append(rest)
        ordered_rows = safe_rows

    total = len(ordered_rows)
    page = ordered_rows[offset : offset + limit]
    cities = list(
        session.scalars(select(Restaurant.city).distinct().order_by(Restaurant.city.asc())).all()
    )

    return RestaurantListResponse(
        items=[RestaurantOut.model_validate(row) for row in page],
        total=total,
        limit=limit,
        offset=offset,
        cities=cities,
    )
