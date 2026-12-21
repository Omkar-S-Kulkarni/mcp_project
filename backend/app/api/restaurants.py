"""FastAPI routes for restaurant search."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.auth import get_optional_user
from backend.app.db.session import get_db
from backend.app.schemas.restaurant import RestaurantListResponse
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.restaurants import list_restaurants

router = APIRouter(tags=["restaurants"])


@router.get("/restaurants", response_model=RestaurantListResponse)
def get_restaurants(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    q: Annotated[
        str | None, Query(max_length=200, description="Text filter (name, cuisine, description)")
    ] = None,
    city: Annotated[str | None, Query(max_length=64, description="Exact city filter")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RestaurantListResponse:
    return list_restaurants(
        db,
        q=q,
        city=city,
        limit=limit,
        offset=offset,
        constraints=user.constraints if user is not None else None,
    )
