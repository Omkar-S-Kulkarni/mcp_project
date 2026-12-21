"""FastAPI route for restaurant menus."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from backend.app.api.auth import get_optional_user
from backend.app.api.clock import get_clock
from backend.app.db.session import get_db
from backend.app.schemas.menu import MenuResponse
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.menu import get_menu

router = APIRouter(tags=["menu"])


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
def read_menu(
    restaurant_id: Annotated[str, Path(min_length=1, max_length=16)],
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    safe_only: Annotated[
        bool,
        Query(description="When authenticated, hide dishes blocked by diet or allergens."),
    ] = True,
) -> MenuResponse:
    return get_menu(
        db,
        restaurant_id,
        constraints=user.constraints if user is not None else None,
        safe_only=safe_only,
        now=clock(),
    )
