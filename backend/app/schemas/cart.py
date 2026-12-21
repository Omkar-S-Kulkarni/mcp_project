"""Pydantic schemas for cart endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AddToCartRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(default=1, ge=1, le=50)


class UpdateCartItemRequest(BaseModel):
    quantity: int = Field(ge=0, le=50)


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class CartOut(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItemOut]
    item_count: int
    subtotal_paise: int
