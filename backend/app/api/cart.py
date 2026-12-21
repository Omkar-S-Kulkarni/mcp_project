"""FastAPI routes for per-user cart management."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.db.session import get_db
from backend.app.schemas.cart import AddToCartRequest, CartOut, UpdateCartItemRequest
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.cart import (
    add_to_cart,
    clear_cart,
    remove_cart_item,
    update_cart_item,
    view_cart,
)

router = APIRouter(prefix="/cart", tags=["cart"])


@router.get("", response_model=CartOut)
def read_cart(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartOut:
    return view_cart(db, user)


@router.post("/items", response_model=CartOut)
def add_item(
    body: AddToCartRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> CartOut:
    return add_to_cart(db, user, dish_id=body.dish_id, quantity=body.quantity, now=clock())


@router.patch("/items/{dish_id}", response_model=CartOut)
def update_item(
    dish_id: Annotated[str, Path(min_length=1, max_length=16)],
    body: UpdateCartItemRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> CartOut:
    return update_cart_item(db, user, dish_id=dish_id, quantity=body.quantity, now=clock())


@router.delete("/items/{dish_id}", response_model=CartOut)
def delete_item(
    dish_id: Annotated[str, Path(min_length=1, max_length=16)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartOut:
    return remove_cart_item(db, user, dish_id=dish_id)


@router.delete("", response_model=CartOut)
def empty_cart(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CartOut:
    return clear_cart(db, user)
