"""Pydantic schemas for menu responses."""

from __future__ import annotations

from pydantic import BaseModel


class SafetyViolationOut(BaseModel):
    code: str
    reason: str
    detail: str


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] | None
    price_paise: int
    prep_minutes: int
    rating: float
    safe: bool
    violations: list[SafetyViolationOut]


class ExcludedDishOut(BaseModel):
    dish_id: str
    name: str
    violations: list[SafetyViolationOut]


class MenuResponse(BaseModel):
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    is_open: bool
    is_open_now: bool = True
    open_status_reason: str = ""
    open_hours: str
    items: list[DishOut]
    total_dishes: int
    excluded_count: int
    excluded: list[ExcludedDishOut]
