"""Genie runtime service: loads MCP tools with user bearer token and runs LangGraph."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import SecretStr

from backend.app.agent.graph import _extract_json_payload, build_genie_graph
from backend.app.config import get_settings
from backend.app.core.errors import AppError
from backend.app.schemas.cart import CartOut
from backend.app.schemas.chat import ChatResponse, ToolTraceEntry
from backend.app.schemas.order import OrderOut, OrderPreviewOut
from backend.app.services.auth import AuthenticatedUser

# Shared in-memory checkpointer for P05 (Postgres checkpointer replaces this in later step).
_CHECKPOINTER = InMemorySaver()


def _make_openrouter_model() -> ChatOpenAI:
    settings = get_settings()
    if not settings.openrouter_api_key.strip() or not settings.openrouter_model.strip():
        raise AppError(
            code="LLM_NOT_CONFIGURED",
            message=(
                "OPENROUTER_API_KEY and OPENROUTER_MODEL must be set in .env before using Genie chat."
            ),
            status_code=503,
            fix_hint="Copy .env.example to .env and add your OpenRouter API key and a tool-calling model id.",
        )
    return ChatOpenAI(
        base_url=settings.openrouter_base_url,
        api_key=SecretStr(settings.openrouter_api_key),
        model=settings.openrouter_model,
        temperature=0,
        timeout=60.0,
    )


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
) -> ChatResponse:
    trace_raw = result.get("tool_trace") or []
    trace = [ToolTraceEntry.model_validate(item) for item in trace_raw]
    preview_obj = (
        OrderPreviewOut.model_validate(pending_preview) if pending_preview is not None else None
    )
    placed_raw = result.get("placed_order")
    order_obj = OrderOut.model_validate(placed_raw) if isinstance(placed_raw, dict) else None

    reply = ""
    if preview_obj is not None:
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
        for msg in reversed(result.get("messages") or []):
            if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
                reply = msg.content.strip()
                break
        if not reply:
            reply = "Done."

    return ChatResponse(
        session_id=session_id,
        reply=reply,
        tool_trace=trace,
        pending_preview=preview_obj,
        order=order_obj,
        cart=cart,
    )


async def run_chat_turn(
    *,
    user: AuthenticatedUser,
    bearer_token: str,
    message: str,
    session_id: str | None = None,
) -> ChatResponse:
    sid = session_id.strip() if session_id and session_id.strip() else str(uuid4())
    model = _make_openrouter_model()
    mcp_tools = await _load_mcp_tools(bearer_token)
    graph = build_genie_graph(model=model, mcp_tools=mcp_tools, checkpointer=_CHECKPOINTER)
    config: Any = {"configurable": {"thread_id": _thread_id(user.user_id, sid)}}

    result: dict[str, Any] = await graph.ainvoke(
        {
            "messages": [HumanMessage(content=message)],
            "user_context": _format_user_context(user),
            "tool_trace": [],
            "placed_order": None,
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
        session_id=sid, result=result, cart=cart, pending_preview=pending_preview
    )


async def confirm_chat_order(
    *,
    user: AuthenticatedUser,
    bearer_token: str,
    session_id: str,
    confirmed: bool,
    confirm_high_value: bool = False,
) -> ChatResponse:
    mcp_tools = await _load_mcp_tools(bearer_token)
    model = _make_openrouter_model()
    graph = build_genie_graph(model=model, mcp_tools=mcp_tools, checkpointer=_CHECKPOINTER)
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
