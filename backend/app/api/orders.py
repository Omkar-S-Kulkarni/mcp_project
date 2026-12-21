"""FastAPI routes for order preview, placement, and status."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.core.errors import AppError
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
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
) -> OrderOut:
    header_key = idempotency_key_header.strip() if idempotency_key_header else None
    body_key = body.idempotency_key.strip() if body.idempotency_key else None
    if header_key and body_key and header_key != body_key:
        raise AppError(
            code="IDEMPOTENCY_KEY_MISMATCH",
            message="Idempotency-Key header does not match body idempotency_key.",
            status_code=400,
        )
    effective_key = body_key or header_key
    order = place_order(
        db,
        user,
        confirmation_id=body.confirmation_id,
        confirm_high_value=body.confirm_high_value,
        delivery_address=body.delivery_address,
        idempotency_key=effective_key,
        now=clock(),
    )
    if order.idempotent_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return order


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
