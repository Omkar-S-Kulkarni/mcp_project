"""FastAPI routes for order preview, placement, and status."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.db.session import get_db
from backend.app.schemas.order import (
    AdvanceOrderRequest,
    OrderOut,
    OrderPreviewOut,
    OrderPreviewRequest,
    PlaceOrderRequest,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.orders import (
    advance_order,
    cancel_order,
    get_order_status,
    list_orders,
    place_order,
    preview_order,
)


class CancelOrderRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=250)


router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewOut)
def preview(
    body: OrderPreviewRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderPreviewOut:
    return preview_order(
        db,
        user,
        delivery_address=body.delivery_address,
        request_budget_paise=body.max_budget_rupees * 100 if body.max_budget_rupees else None,
        now=clock(),
    )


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
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> list[OrderOut]:
    return list_orders(db, user, now=clock())


@router.get("/{order_id}", response_model=OrderOut)
def get_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderOut:
    return get_order_status(db, user, order_id, now=clock())


@router.post("/{order_id}/advance", response_model=OrderOut)
def advance_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    body: AdvanceOrderRequest | None = None,
) -> OrderOut:
    """Dev-only endpoint to fast-forward an order along legal lifecycle transitions."""
    return advance_order(
        db,
        user,
        order_id,
        target_status=body.target_status if body else None,
        now=clock(),
    )


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    body: CancelOrderRequest | None = None,
) -> OrderOut:
    return cancel_order(db, user, order_id, reason=body.reason if body else None, now=clock())
