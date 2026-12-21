"""Pydantic schemas for Genie chat and explicit Confirm endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.app.schemas.cart import CartOut
from backend.app.schemas.order import OrderOut, OrderPreviewOut


class ToolTraceEntry(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float
    status: str
    summary: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=128)


class ConfirmOrderRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    confirmed: bool
    confirm_high_value: bool = False


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    pending_preview: OrderPreviewOut | None = None
    order: OrderOut | None = None
    cart: CartOut
