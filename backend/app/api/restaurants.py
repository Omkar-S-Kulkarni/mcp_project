"""FastAPI routes for restaurant search with full filters and explainable ranking."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.auth import get_optional_user
from backend.app.api.clock import get_clock
from backend.app.core.errors import AppError
from backend.app.core.safety import Diet
from backend.app.db.session import get_db
from backend.app.schemas.restaurant import RestaurantListResponse
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.restaurants import list_restaurants

router = APIRouter(tags=["restaurants"])


@router.get("/restaurants", response_model=RestaurantListResponse)
def get_restaurants(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    q: Annotated[
        str | None, Query(max_length=200, description="Text filter (name, cuisine, description)")
    ] = None,
    city: Annotated[str | None, Query(max_length=64, description="Exact city filter")] = None,
    cuisine: Annotated[str | None, Query(max_length=64, description="Exact cuisine filter")] = None,
    diet: Annotated[
        Diet | None, Query(description="Diet filter (tighten-only when authenticated)")
    ] = None,
    dish_query: Annotated[
        str | None, Query(max_length=120, description="Dish keyword (e.g. 'veg biryani')")
    ] = None,
    min_price_rupees: Annotated[int | None, Query(ge=0, le=100_000)] = None,
    max_price_rupees: Annotated[int | None, Query(gt=0, le=100_000)] = None,
    min_rating: Annotated[float | None, Query(ge=0.0, le=5.0)] = None,
    min_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(gt=0, le=240)] = None,
    user_lat: Annotated[
        float | None, Query(ge=-90.0, le=90.0, description="Optional user latitude for ETA")
    ] = None,
    user_lng: Annotated[
        float | None, Query(ge=-180.0, le=180.0, description="Optional user longitude for ETA")
    ] = None,
    open_only: Annotated[bool, Query(description="Return only open restaurants")] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> RestaurantListResponse:
    if (user_lat is None) != (user_lng is None):
        raise AppError(
            code="INVALID_COORDS",
            message="Both user_lat and user_lng must be provided together.",
            status_code=400,
            fix_hint="Supply both user_lat and user_lng or omit both.",
        )
    explicit_coords = (
        (user_lat, user_lng) if user_lat is not None and user_lng is not None else None
    )
    return list_restaurants(
        db,
        q=q,
        city=city,
        cuisine=cuisine,
        diet=diet,
        dish_query=dish_query,
        min_price_rupees=min_price_rupees,
        max_price_rupees=max_price_rupees,
        min_rating=min_rating,
        min_spice=min_spice,
        max_spice=max_spice,
        max_eta_minutes=max_eta_minutes,
        open_only=open_only,
        limit=limit,
        offset=offset,
        constraints=user.constraints if user is not None else None,
        user_id=user.user_id if user is not None else None,
        user_coords=explicit_coords,
        now=clock(),
    )
