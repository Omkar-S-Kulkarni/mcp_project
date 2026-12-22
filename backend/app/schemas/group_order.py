"""Pydantic schemas for expiring, revocable Group Orders (P39)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from backend.app.core.safety import Diet
from backend.app.schemas.auth import _normalize_allergen_list
from backend.app.schemas.order import OrderOut, OrderPreviewOut


class GroupOrderCreateRequest(BaseModel):
    restaurant_id: str | None = Field(default=None, max_length=16)
    expires_in_minutes: int = Field(default=120, ge=5, le=1440)


class GroupItemAddRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(default=1, ge=1, le=20)


class GuestItemAddRequest(BaseModel):
    guest_name: str = Field(min_length=1, max_length=80)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=32)
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(default=1, ge=1, le=20)

    @field_validator("guest_name")
    @classmethod
    def _clean_guest_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("guest_name must not be blank")
        return cleaned

    @field_validator("allergens")
    @classmethod
    def _norm_allergens(cls, value: list[str]) -> list[str]:
        return _normalize_allergen_list(value)


class GroupItemOut(BaseModel):
    id: str
    participant_name: str
    participant_role: Literal["host", "guest"]
    diet_checked: str
    allergens_checked: list[str]
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class PersonSplitOut(BaseModel):
    participant_name: str
    participant_role: Literal["host", "guest"]
    subtotal_paise: int
    item_count: int
    items: list[GroupItemOut]


class GroupOrderPublicOut(BaseModel):
    """Guest-safe group order view: never exposes host email, address, user_id, or orders."""

    group_id: str
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    status: str
    expires_at: datetime
    items: list[GroupItemOut]
    per_person_split: list[PersonSplitOut]
    subtotal_paise: int
    delivery_fee_paise: int
    total_paise: int


class GroupOrderHostCreateOut(BaseModel):
    group: GroupOrderPublicOut
    join_token: str
    join_path: str


class GroupOrderPreviewRequest(BaseModel):
    delivery_address: str | None = Field(default=None, max_length=500)


class GroupOrderPlaceRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=128)
    confirm_high_value: bool = False
    delivery_address: str | None = Field(default=None, max_length=500)


class GroupOrderPreviewOut(BaseModel):
    group: GroupOrderPublicOut
    preview: OrderPreviewOut


class GroupOrderPlaceOut(BaseModel):
    group: GroupOrderPublicOut
    order: OrderOut
