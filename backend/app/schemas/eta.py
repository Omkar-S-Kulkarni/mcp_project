"""Shared Pydantic schema for delivery ETA breakdowns."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

LocationSource = Literal["request_coords", "profile_coords", "city_center", "fallback"]


class EtaBreakdownOut(BaseModel):
    eta_minutes: int
    prep_minutes: int
    distance_km: float | None = None
    minutes_per_km: float
    travel_minutes: int
    location_source: LocationSource
    location_label: str
    summary: str
