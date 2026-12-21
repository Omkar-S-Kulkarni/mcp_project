"""Pydantic schemas for restaurant endpoints."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class RestaurantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class RestaurantListResponse(BaseModel):
    items: list[RestaurantOut]
    total: int
    limit: int
    offset: int
    cities: list[str]
