"""Pydantic schemas for profile onboarding/editing and personal MCP tokens."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from backend.app.core.safety import Diet
from backend.app.schemas.auth import _normalize_allergen_list


class ProfileOut(BaseModel):
    user_id: str
    email: str
    display_name: str | None = None
    address: str
    city: str
    lat: float | None = None
    lng: float | None = None
    diet: Diet
    allergens: list[str]
    default_budget_rupees: int
    default_budget_paise: int
    is_eval: bool = False


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, min_length=1, max_length=64)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: Diet | None = None
    allergens: list[str] | None = Field(default=None, max_length=32)
    default_budget_rupees: int | None = Field(default=None, gt=0, le=1_000_000)

    @field_validator("city")
    @classmethod
    def _strip_city(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("city must not be blank")
        return cleaned

    @field_validator("allergens")
    @classmethod
    def _normalize_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_allergen_list(value)


class ProfileUpdateResponse(BaseModel):
    profile: ProfileOut
    safety_constraints_changed: bool
    invalidated_previews: int


class McpTokenCreateRequest(BaseModel):
    label: str = Field(default="mcp-client", min_length=1, max_length=64)
    expires_in_days: int | None = Field(default=30, gt=0, le=365)

    @field_validator("label")
    @classmethod
    def _strip_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("label must not be blank")
        return cleaned


class McpTokenMetaOut(BaseModel):
    id: str
    label: str
    created_at: datetime
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    active: bool


class McpTokenCreateResponse(BaseModel):
    token_meta: McpTokenMetaOut
    token: str
    token_prefix: str
    warning: str = "Copy this MCP token now — it will never be shown again."


class McpClientConfigsOut(BaseModel):
    mcp_url: str
    cursor_json: str
    claude_desktop_json: str
    inspector_command: str
    curl_command: str


class UsualOrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise: int


class UsualOrderOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    meal_window: str
    order_count: int
    same_window_count: int
    last_ordered_at: datetime
    estimated_subtotal_paise: int
    items: list[UsualOrderItemOut]
    reason: str


class PreferenceMemoryOut(BaseModel):
    has_usual: bool
    meal_window: str
    cleared_at: datetime | None = None
    suggestion: UsualOrderOut | None = None


class PreferenceMemoryClearOut(BaseModel):
    cleared: bool
    cleared_at: datetime


class ContextualSuggestionItemOut(BaseModel):
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    price_paise: int
    eta_minutes: int
    rating: float
    reason: str


class ContextualSuggestionsOut(BaseModel):
    meal_window: str
    weather_condition: str
    weather_source: str
    temperature_c: float | None = None
    weather_summary: str
    city: str
    suggestions: list[ContextualSuggestionItemOut]
