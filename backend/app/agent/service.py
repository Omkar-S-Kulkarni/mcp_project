"""Genie runtime service: loads MCP tools with user bearer token and runs LangGraph."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from backend.app.agent.graph import _extract_json_payload, build_genie_graph
from backend.app.agent.router import TurnTelemetryAccumulator, build_model_router
from backend.app.config import get_settings
from backend.app.core.confirmation_gate import classify_confirmation_reply
from backend.app.core.errors import AppError
from backend.app.schemas.cart import CartOut
from backend.app.schemas.chat import ChatResponse, LlmTelemetryOut, ToolTraceEntry
from backend.app.schemas.order import OrderOut, OrderPreviewOut
from backend.app.services.auth import AuthenticatedUser

# Fallback in-memory checkpointer when no DB checkpointer is passed (e.g. unit tests).
_CHECKPOINTER = InMemorySaver()


class HttpCartOps:
    """Thin authenticated REST adapter so Genie edits never import SQLAlchemy/app.db."""

    def __init__(self, *, api_base_url: str, bearer_token: str) -> None:
        self.base_url = api_base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {bearer_token}"}

    async def clear_cart(self) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            resp = await client.delete("/cart", headers=self.headers)
            resp.raise_for_status()
            return dict(resp.json())

    async def update_item_quantity(self, dish_id: str, quantity: int) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            resp = await client.patch(
                f"/cart/items/{dish_id}",
                headers=self.headers,
                json={"quantity": quantity},
            )
            resp.raise_for_status()
            return dict(resp.json())

    async def remove_item(self, dish_id: str) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            resp = await client.delete(f"/cart/items/{dish_id}", headers=self.headers)
            resp.raise_for_status()
            return dict(resp.json())

    async def list_orders(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=10.0) as client:
            resp = await client.get("/orders", headers=self.headers)
            resp.raise_for_status()
            data = resp.json()
            return list(data) if isinstance(data, list) else []


def _thread_id(user_id: str, session_id: str) -> str:
    return f"{user_id}:{session_id}"


def _format_user_context(user: AuthenticatedUser) -> str:
    allergens = ", ".join(user.allergens) if user.allergens else "none"
    return (
        f"city={user.city}; diet={user.diet}; allergens={allergens}; "
        f"default_budget_rupees={user.default_budget_paise // 100}"
    )


async def _load_mcp_tools(bearer_token: str) -> list[Any]:
    settings = get_settings()
    client = MultiServerMCPClient(
        {
            "twiggy": {
                "transport": "streamable_http",
                "url": settings.effective_mcp_server_url,
                "headers": {"Authorization": f"Bearer {bearer_token}"},
            }
        }
    )
    return await client.get_tools()


async def _fetch_cart_via_mcp(mcp_tools: list[Any]) -> CartOut:
    view_tool = next((t for t in mcp_tools if t.name == "view_cart"), None)
    if view_tool is None:
        return CartOut(
            restaurant_id=None, restaurant_name=None, items=[], item_count=0, subtotal_paise=0
        )
    raw = await view_tool.ainvoke({})
    payload = _extract_json_payload(raw)
    if payload is None:
        return CartOut(
            restaurant_id=None, restaurant_name=None, items=[], item_count=0, subtotal_paise=0
        )
    return CartOut.model_validate(payload)


def _build_response(
    *,
    session_id: str,
    result: dict[str, Any],
    cart: CartOut,
    pending_preview: dict[str, Any] | None,
    llm_telemetry: LlmTelemetryOut | None = None,
) -> ChatResponse:
    trace_raw = result.get("tool_trace") or []
    trace = [ToolTraceEntry.model_validate(item) for item in trace_raw]
    preview_obj = (
        OrderPreviewOut.model_validate(pending_preview) if pending_preview is not None else None
    )
    placed_raw = result.get("placed_order")
    order_obj = OrderOut.model_validate(placed_raw) if isinstance(placed_raw, dict) else None

    reply = ""
    last_ai_text = ""
    for msg in reversed(result.get("messages") or []):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            last_ai_text = msg.content.strip()
            break

    if preview_obj is not None:
        if last_ai_text.startswith(
            ("This order is over ₹2,000", "Your previous order preview expired")
        ):
            reply = last_ai_text
        else:
            total_rs = preview_obj.total_paise / 100
            eta_text = (
                preview_obj.eta_breakdown.summary
                if preview_obj.eta_breakdown is not None
                else f"{preview_obj.eta_minutes} min"
            )
            reply = (
                f"I prepared your order from {preview_obj.restaurant_name} "
                f"(Total: ₹{total_rs:.2f}, ETA: {eta_text}). "
                "Review the preview and click Confirm to place your order."
            )
    else:
        reply = last_ai_text or "Done."

    return ChatResponse(
        session_id=session_id,
        reply=reply,
        tool_trace=trace,
        pending_preview=preview_obj,
        order=order_obj,
        cart=cart,
        llm_telemetry=llm_telemetry,
        extracted_constraints=result.get("extracted_constraints"),
    )


async def run_chat_turn(
    *,
    user: AuthenticatedUser,
    bearer_token: str,
    message: str,
    session_id: str | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> ChatResponse:
    settings = get_settings()
    sid = session_id.strip() if session_id and session_id.strip() else str(uuid4())
    telemetry = TurnTelemetryAccumulator()
    model = build_model_router(settings=settings, telemetry=telemetry)
    mcp_tools = await _load_mcp_tools(bearer_token)
    api_base = settings.effective_mcp_server_url.removesuffix("/mcp")
    cart_ops = HttpCartOps(api_base_url=api_base, bearer_token=bearer_token)
    graph = build_genie_graph(
        model=model,
        mcp_tools=mcp_tools,
        checkpointer=checkpointer or _CHECKPOINTER,
        max_steps=settings.llm_max_steps,
        cart_ops=cart_ops,
    )
    config: Any = {"configurable": {"thread_id": _thread_id(user.user_id, sid)}}

    existing_snap = graph.get_state(config)
    pending_interrupt = (
        existing_snap.interrupts[0].value
        if existing_snap.interrupts and isinstance(existing_snap.interrupts[0].value, dict)
        else None
    )
    if pending_interrupt and isinstance(pending_interrupt.get("preview"), dict):
        active_preview = pending_interrupt["preview"]
        awaiting_hv = bool(pending_interrupt.get("awaiting_high_value_confirm"))
        classification = classify_confirmation_reply(message)

        if classification == "unclear":
            cart = await _fetch_cart_via_mcp(mcp_tools)
            return ChatResponse(
                session_id=sid,
                reply=(
                    "I'm waiting for your confirmation on the order preview above. "
                    "Reply 'yes' to place it, 'no' to cancel, or tell me what to change."
                ),
                tool_trace=[],
                pending_preview=OrderPreviewOut.model_validate(active_preview),
                order=None,
                cart=cart,
                llm_telemetry=telemetry.to_schema(),
            )

        if classification == "yes":
            requires_hv = bool(active_preview.get("requires_high_value_confirm"))
            result = await graph.ainvoke(
                Command(
                    resume={
                        "confirmed": True,
                        "confirm_high_value": (not requires_hv) or awaiting_hv,
                    }
                ),
                config=config,
            )
        elif classification == "no":
            result = await graph.ainvoke(
                Command(resume={"confirmed": False}),
                config=config,
            )
        else:
            # classification == "edit": dismiss stale interrupt, then run edit turn to re-preview.
            await graph.ainvoke(Command(resume={"confirmed": False}), config=config)
            result = await graph.ainvoke(
                {
                    "messages": [HumanMessage(content=message)],
                    "user_context": _format_user_context(user),
                    "tool_trace": [],
                    "placed_order": None,
                    "agent_steps": 0,
                    "repair_attempts": 0,
                },
                config=config,
            )
    else:
        result = await graph.ainvoke(
            {
                "messages": [HumanMessage(content=message)],
                "user_context": _format_user_context(user),
                "tool_trace": [],
                "placed_order": None,
                "agent_steps": 0,
                "repair_attempts": 0,
            },
            config=config,
        )

    snapshot = graph.get_state(config)
    pending_preview: dict[str, Any] | None = None
    if snapshot.interrupts:
        val = snapshot.interrupts[0].value
        if isinstance(val, dict) and isinstance(val.get("preview"), dict):
            pending_preview = val["preview"]

    cart = await _fetch_cart_via_mcp(mcp_tools)
    return _build_response(
        session_id=sid,
        result=result,
        cart=cart,
        pending_preview=pending_preview,
        llm_telemetry=telemetry.to_schema(),
    )


async def confirm_chat_order(
    *,
    user: AuthenticatedUser,
    bearer_token: str,
    session_id: str,
    confirmed: bool,
    confirm_high_value: bool = False,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> ChatResponse:
    settings = get_settings()
    mcp_tools = await _load_mcp_tools(bearer_token)
    telemetry = TurnTelemetryAccumulator()
    model = build_model_router(settings=settings, telemetry=telemetry)
    api_base = settings.effective_mcp_server_url.removesuffix("/mcp")
    cart_ops = HttpCartOps(api_base_url=api_base, bearer_token=bearer_token)
    graph = build_genie_graph(
        model=model,
        mcp_tools=mcp_tools,
        checkpointer=checkpointer or _CHECKPOINTER,
        max_steps=settings.llm_max_steps,
        cart_ops=cart_ops,
    )
    config: Any = {"configurable": {"thread_id": _thread_id(user.user_id, session_id)}}

    snapshot = graph.get_state(config)
    if not snapshot.interrupts:
        raise AppError(
            code="NO_PENDING_CONFIRMATION",
            message="There is no order preview waiting for confirmation in this chat session.",
            status_code=409,
            fix_hint="Ask Genie to prepare an order preview first.",
        )

    result: dict[str, Any] = await graph.ainvoke(
        Command(resume={"confirmed": confirmed, "confirm_high_value": confirm_high_value}),
        config=config,
    )
    cart = await _fetch_cart_via_mcp(mcp_tools)
    # Handle case where high-value order still awaits second confirmation.
    next_snap = graph.get_state(config)
    pending_preview: dict[str, Any] | None = None
    if next_snap.interrupts:
        val = next_snap.interrupts[0].value
        if isinstance(val, dict) and isinstance(val.get("preview"), dict):
            pending_preview = val["preview"]

    return _build_response(
        session_id=session_id,
        result=result,
        cart=cart,
        pending_preview=pending_preview,
    )


def reset_checkpointer_for_tests() -> None:
    """Clear in-memory conversation state between tests."""
    global _CHECKPOINTER
    _CHECKPOINTER = InMemorySaver()
