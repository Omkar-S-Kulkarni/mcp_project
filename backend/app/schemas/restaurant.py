"""Pydantic schemas for restaurant search and inline matching dishes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.eta import EtaBreakdownOut


class DishMatchOut(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    price_paise: int
    prep_minutes: int
    eta_minutes: int | None = None
    rating: float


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
    is_open_now: bool = True
    open_status_reason: str = ""
    price_band: int
    estimated_eta_minutes: int | None = None
    eta_breakdown: EtaBreakdownOut | None = None
    matching_safe_dishes: int = 0
    min_matching_price_paise: int | None = None
    rank_score: float = 0.0
    rank_reason: str = ""
    matching_dishes: list[DishMatchOut] = Field(default_factory=list)


class RestaurantListResponse(BaseModel):
    items: list[RestaurantOut]
    total: int
    limit: int
    offset: int
    has_more: bool = False
    cities: list[str]
    location_used: str | None = None
    note: str | None = None
