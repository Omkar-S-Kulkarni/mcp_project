"""FastAPI routes for expiring, revocable Group Orders (P39)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.db.session import get_db
from backend.app.schemas.group_order import (
    GroupItemAddRequest,
    GroupOrderCreateRequest,
    GroupOrderHostCreateOut,
    GroupOrderPlaceOut,
    GroupOrderPlaceRequest,
    GroupOrderPreviewOut,
    GroupOrderPreviewRequest,
    GroupOrderPublicOut,
    GuestItemAddRequest,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.group_orders import (
    add_guest_item_by_token,
    add_host_item,
    create_group_order,
    get_group_order_public,
    place_group_order,
    preview_group_order,
    revoke_group_order,
)

router = APIRouter(prefix="/api/group-orders", tags=["group-orders"])


@router.post("", response_model=GroupOrderHostCreateOut, status_code=status.HTTP_201_CREATED)
def create_group(
    body: GroupOrderCreateRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderHostCreateOut:
    return create_group_order(db, user, body, now=clock())


@router.post("/{group_id}/items", response_model=GroupOrderPublicOut)
def host_add_item(
    group_id: Annotated[str, Path(min_length=1, max_length=64)],
    body: GroupItemAddRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderPublicOut:
    return add_host_item(
        db,
        user,
        group_id,
        dish_id=body.dish_id,
        quantity=body.quantity,
        now=clock(),
    )


@router.post("/{group_id}/revoke", response_model=GroupOrderPublicOut)
def host_revoke(
    group_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderPublicOut:
    return revoke_group_order(db, user, group_id, now=clock())


@router.post("/{group_id}/preview", response_model=GroupOrderPreviewOut)
def host_preview(
    group_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    body: GroupOrderPreviewRequest | None = None,
) -> GroupOrderPreviewOut:
    return preview_group_order(
        db,
        user,
        group_id,
        delivery_address=body.delivery_address if body else None,
        now=clock(),
    )


@router.post(
    "/{group_id}/place", response_model=GroupOrderPlaceOut, status_code=status.HTTP_201_CREATED
)
def host_place(
    group_id: Annotated[str, Path(min_length=1, max_length=64)],
    body: GroupOrderPlaceRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderPlaceOut:
    return place_group_order(
        db,
        user,
        group_id,
        confirmation_id=body.confirmation_id,
        confirm_high_value=body.confirm_high_value,
        delivery_address=body.delivery_address,
        now=clock(),
    )


@router.get("/join/{join_token}", response_model=GroupOrderPublicOut)
def guest_view_group(
    join_token: Annotated[str, Path(min_length=4, max_length=128)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderPublicOut:
    return get_group_order_public(db, join_token, now=clock())


@router.post("/join/{join_token}/items", response_model=GroupOrderPublicOut)
def guest_add_item(
    join_token: Annotated[str, Path(min_length=4, max_length=128)],
    body: GuestItemAddRequest,
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> GroupOrderPublicOut:
    return add_guest_item_by_token(db, join_token, body, now=clock())
