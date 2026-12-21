"""FastAPI routes for order preview, placement, and status."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.db.session import get_db
from backend.app.schemas.order import (
    OrderOut,
    OrderPreviewOut,
    OrderPreviewRequest,
    PlaceOrderRequest,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.orders import (
    get_order_status,
    list_orders,
    place_order,
    preview_order,
)

router = APIRouter(prefix="/orders", tags=["orders"])


def get_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(UTC)


@router.post("/preview", response_model=OrderPreviewOut)
def preview(
    body: OrderPreviewRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderPreviewOut:
    return preview_order(db, user, delivery_address=body.delivery_address, now=clock())


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def place(
    body: PlaceOrderRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderOut:
    return place_order(
        db,
        user,
        confirmation_id=body.confirmation_id,
        confirm_high_value=body.confirm_high_value,
        delivery_address=body.delivery_address,
        now=clock(),
    )


@router.get("", response_model=list[OrderOut])
def get_all_orders(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[OrderOut]:
    return list_orders(db, user)


@router.get("/{order_id}", response_model=OrderOut)
def get_single_order(
    order_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> OrderOut:
    return get_order_status(db, user, order_id)
