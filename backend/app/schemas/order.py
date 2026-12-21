"""Pydantic schemas for order preview, placement, and status endpoints."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from backend.app.schemas.eta import EtaBreakdownOut
from backend.app.schemas.menu import ExcludedDishOut


class OrderPreviewRequest(BaseModel):
    delivery_address: str | None = Field(default=None, max_length=500)
    max_budget_rupees: int | None = Field(default=None, gt=0, le=1_000_000)


class PreviewLineItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    prep_minutes: int


class SafetyReceiptOut(BaseModel):
    diet_checked: str
    allergens_checked: list[str]
    all_passed: bool
    checks_passed: list[str]
    excluded: list[ExcludedDishOut]


class OrderPreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    items: list[PreviewLineItemOut]
    item_count: int
    subtotal_paise: int
    delivery_fee_paise: int
    total_paise: int
    eta_minutes: int
    eta_breakdown: EtaBreakdownOut | None = None
    requires_high_value_confirm: bool
    exceeds_default_budget: bool
    warnings: list[str]
    safety_receipt: SafetyReceiptOut


class PlaceOrderRequest(BaseModel):
    confirmation_id: str | None = Field(default=None, max_length=128)
    confirm_high_value: bool = False
    delivery_address: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=128)


class OrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class OrderEventOut(BaseModel):
    status: str
    note: str | None
    occurred_at: datetime


class OrderOut(BaseModel):
    order_id: str
    confirmation_id: str
    restaurant_id: str
    restaurant_name: str
    status: str
    delivery_address: str
    subtotal_paise: int
    delivery_fee_paise: int
    total_paise: int
    eta_minutes: int
    remaining_eta_minutes: int | None = None
    eta_breakdown: EtaBreakdownOut | None = None
    high_value_confirmed: bool
    idempotent_replay: bool = False
    placed_at: datetime
    updated_at: datetime
    cancelled_at: datetime | None
    items: list[OrderItemOut]
    events: list[OrderEventOut]


class AdvanceOrderRequest(BaseModel):
    target_status: str | None = Field(default=None, max_length=32)
