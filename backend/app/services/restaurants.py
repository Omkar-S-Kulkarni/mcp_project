"""Restaurant query service (shared by REST and MCP layers)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.db.models import Restaurant
from backend.app.schemas.restaurant import RestaurantListResponse, RestaurantOut


def list_restaurants(
    session: Session,
    *,
    q: str | None = None,
    city: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> RestaurantListResponse:
    """List restaurants with optional case-insensitive text and city filters."""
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

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc()).limit(limit).offset(offset)
    ).all()
    cities = list(
        session.scalars(select(Restaurant.city).distinct().order_by(Restaurant.city.asc())).all()
    )

    return RestaurantListResponse(
        items=[RestaurantOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
        cities=cities,
    )
