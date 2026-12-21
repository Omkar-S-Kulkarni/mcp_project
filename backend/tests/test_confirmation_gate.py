"""P24 tests: LangGraph confirmation gate, yes/no/edit/unclear, >₹2000 second yes, expiry re-preview, and fake-model guard."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.agent.graph import build_genie_graph
from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.confirmation_gate import classify_confirmation_reply, is_preview_expired
from backend.app.db.models import Dish, Order
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock

IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p24.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", "yes"),
        ("Yes, please!", "yes"),
        ("confirm", "yes"),
        ("ok", "yes"),
        ("place the order", "yes"),
        ("no", "no"),
        ("nope", "no"),
        ("cancel", "no"),
        ("never mind", "no"),
        ("yes but make it two", "edit"),
        ("make it 3", "edit"),
        ("change address to 99 Banjara Hills", "edit"),
        ("remove it", "edit"),
        ("maybe", "unclear"),
        ("how spicy is it?", "unclear"),
    ],
)
def test_classify_confirmation_reply(text: str, expected: str) -> None:
    assert classify_confirmation_reply(text) == expected


def test_is_preview_expired() -> None:
    now = datetime(2026, 12, 21, 14, 0, tzinfo=UTC)
    assert is_preview_expired({"expires_at": (now - timedelta(seconds=1)).isoformat()}, now=now)
    assert not is_preview_expired(
        {"expires_at": (now + timedelta(seconds=30)).isoformat()}, now=now
    )


def test_fake_model_always_calling_place_order_never_places_order() -> None:
    placed_calls = 0

    @tool
    def search_restaurants(query: str = "") -> str:
        """Search restaurants."""
        return json.dumps({"items": [], "total": 0})

    @tool
    def get_menu(restaurant_id: str) -> str:
        """Get menu."""
        return json.dumps({"items": []})

    @tool
    def add_to_cart(dish_id: str, quantity: int = 1) -> str:
        """Add to cart."""
        return json.dumps({"items": []})

    @tool
    def view_cart() -> str:
        """View cart."""
        return json.dumps({"items": []})

    @tool
    def preview_order() -> str:
        """Preview order."""
        return json.dumps({"confirmation_id": "c1", "total_paise": 20000})

    @tool
    def place_order(confirmation_id: str) -> str:
        """Place order."""
        nonlocal placed_calls
        placed_calls += 1
        return json.dumps(
            {"order_id": "o1", "total_paise": 20000, "eta_minutes": 30, "status": "PLACED"}
        )

    class _AlwaysPlaceModel:
        def __init__(self) -> None:
            self.bound_names: list[str] = []

        def bind_tools(self, tools: Any) -> _AlwaysPlaceModel:
            self.bound_names = [t.name for t in tools]
            return self

        async def ainvoke(self, messages: Any) -> AIMessage:
            _ = messages
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": "call_place", "name": "place_order", "args": {"confirmation_id": "fake"}}
                ],
            )

    model = _AlwaysPlaceModel()
    graph = build_genie_graph(
        model=model,
        mcp_tools=[
            search_restaurants,
            get_menu,
            add_to_cart,
            view_cart,
            preview_order,
            place_order,
        ],
        checkpointer=InMemorySaver(),
        max_steps=3,
    )
    assert "place_order" not in model.bound_names
    out = asyncio.run(
        graph.ainvoke(
            {
                "messages": [HumanMessage(content="veg biryani")],
                "user_context": "diet=veg",
            },
            config={"configurable": {"thread_id": "always-place"}},
        )
    )
    assert placed_calls == 0
    assert out.get("placed_order") is None
    assert any(t.get("status") == "blocked" for t in (out.get("tool_trace") or []))


def test_expiry_repreviews_and_high_value_requires_second_yes() -> None:
    placed_orders: list[str] = []
    preview_counter = 0

    @tool
    def search_restaurants(query: str = "") -> str:
        """Search restaurants."""
        return json.dumps({"items": [], "total": 0})

    @tool
    def get_menu(restaurant_id: str) -> str:
        """Get menu."""
        return json.dumps({"items": []})

    @tool
    def add_to_cart(dish_id: str, quantity: int = 1) -> str:
        """Add to cart."""
        return json.dumps({"items": []})

    @tool
    def view_cart() -> str:
        """View cart."""
        return json.dumps({"items": []})

    @tool
    def preview_order(delivery_address: str | None = None) -> str:
        """Preview order."""
        nonlocal preview_counter
        preview_counter += 1
        _ = delivery_address
        exp = (
            datetime.now(UTC) - timedelta(seconds=10)
            if preview_counter == 1
            else datetime.now(UTC) + timedelta(minutes=5)
        )
        return json.dumps(
            {
                "confirmation_id": f"conf-{preview_counter}",
                "expires_at": exp.isoformat(),
                "restaurant_id": "R001",
                "restaurant_name": "Spice Hub",
                "delivery_address": "12 MG Road",
                "items": [
                    {
                        "dish_id": "D0001",
                        "name": "Royal Biryani",
                        "quantity": 10,
                        "unit_price_paise": 25000,
                        "line_total_paise": 250000,
                        "prep_minutes": 20,
                    }
                ],
                "item_count": 10,
                "subtotal_paise": 250000,
                "delivery_fee_paise": 2900,
                "total_paise": 252900,
                "eta_minutes": 35,
                "requires_high_value_confirm": True,
                "exceeds_default_budget": True,
                "warnings": ["High-value order over ₹2,000"],
                "safety_receipt": {
                    "diet_checked": "veg",
                    "allergens_checked": [],
                    "all_passed": True,
                    "checks_passed": ["veg"],
                    "excluded": [],
                },
            }
        )

    @tool
    def place_order(
        confirmation_id: str,
        confirm_high_value: bool = False,
        idempotency_key: str = "",
        delivery_address: str = "",
    ) -> str:
        """Place order."""
        _ = (idempotency_key, delivery_address)
        if confirmation_id == "conf-1":
            return json.dumps({"code": "CONFIRMATION_EXPIRED", "message": "Preview expired"})
        if not confirm_high_value:
            return json.dumps({"code": "HIGH_VALUE_CONFIRM_REQUIRED", "message": "Need 2nd yes"})
        placed_orders.append("ORD-HV-1")
        return json.dumps(
            {
                "order_id": "ORD-HV-1",
                "confirmation_id": confirmation_id,
                "restaurant_id": "R001",
                "restaurant_name": "Spice Hub",
                "status": "PLACED",
                "delivery_address": "12 MG Road",
                "subtotal_paise": 250000,
                "delivery_fee_paise": 2900,
                "total_paise": 252900,
                "eta_minutes": 35,
                "high_value_confirmed": True,
                "placed_at": datetime.now(UTC).isoformat(),
                "updated_at": datetime.now(UTC).isoformat(),
                "cancelled_at": None,
                "items": [],
                "events": [],
            }
        )

    class _PreviewModel:
        def bind_tools(self, tools: Any) -> _PreviewModel:
            _ = tools
            return self

        async def ainvoke(self, messages: Any) -> AIMessage:
            _ = messages
            return AIMessage(
                content="",
                tool_calls=[{"id": "p1", "name": "preview_order", "args": {}}],
            )

    from langgraph.types import Command

    graph = build_genie_graph(
        model=_PreviewModel(),
        mcp_tools=[
            search_restaurants,
            get_menu,
            add_to_cart,
            view_cart,
            preview_order,
            place_order,
        ],
        checkpointer=InMemorySaver(),
    )
    cfg: Any = {"configurable": {"thread_id": "hv-exp-1"}}

    # 1. Initial preview (conf-1, already expired, >₹2000)
    asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="veg biryani")], "user_context": "diet=veg"},
            config=cfg,
        )
    )
    snap1 = graph.get_state(cfg)
    assert snap1.interrupts[0].value["preview"]["confirmation_id"] == "conf-1"
    assert placed_orders == []

    # 2. First yes without high-value confirm -> asks for second yes, 0 orders placed
    asyncio.run(
        graph.ainvoke(Command(resume={"confirmed": True, "confirm_high_value": False}), config=cfg)
    )
    snap2 = graph.get_state(cfg)
    assert snap2.interrupts[0].value["awaiting_high_value_confirm"] is True
    assert placed_orders == []

    # 3. Second yes on expired conf-1 -> re-previews to conf-2, 0 orders placed
    asyncio.run(
        graph.ainvoke(Command(resume={"confirmed": True, "confirm_high_value": True}), config=cfg)
    )
    snap3 = graph.get_state(cfg)
    assert snap3.interrupts[0].value["preview"]["confirmation_id"] == "conf-2"
    assert placed_orders == []

    # 4. Confirm fresh conf-2 with high-value confirm -> places order
    res4 = asyncio.run(
        graph.ainvoke(Command(resume={"confirmed": True, "confirm_high_value": True}), config=cfg)
    )
    assert res4["placed_order"]["order_id"] == "ORD-HV-1"
    assert placed_orders == ["ORD-HV-1"]


class _BiryaniMockServer:
    def __init__(self, dish_id: str) -> None:
        self.dish_id = dish_id
        self.calls = 0

    def start(self) -> tuple[HTTPServer, str]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                _ = (format, args)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                _ = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.calls += 1
                if outer.calls % 2 == 1:
                    msg_payload: dict[str, Any] = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"ac-{outer.calls}",
                                "type": "function",
                                "function": {
                                    "name": "add_to_cart",
                                    "arguments": json.dumps(
                                        {"dish_id": outer.dish_id, "quantity": 1}
                                    ),
                                },
                            }
                        ],
                    }
                else:
                    msg_payload = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"pv-{outer.calls}",
                                "type": "function",
                                "function": {"name": "preview_order", "arguments": "{}"},
                            }
                        ],
                    }
                resp = {
                    "id": f"chatcmpl-{outer.calls}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": "mock/p24",
                    "choices": [{"index": 0, "message": msg_payload, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                }
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, f"http://127.0.0.1:{server.server_port}/v1"


def test_http_chat_unclear_edit_repreview_no_and_yes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_MODEL", "mock/p24")
    port = _free_port()
    monkeypatch.setenv("MCP_SERVER_URL", f"http://127.0.0.1:{port}/mcp")
    get_settings.cache_clear()

    with get_session_factory()() as s:
        from backend.app.db.models import Restaurant

        open_hyderabad_ids = {
            r.id
            for r in s.scalars(select(Restaurant).where(Restaurant.city == "Hyderabad")).all()
            if r.is_open
        }
        dish = next(
            d
            for d in s.scalars(select(Dish).where(Dish.veg_type == "veg")).all()
            if d.restaurant_id in open_hyderabad_ids
            and "biryani" in d.name.lower()
            and d.price_paise <= 30000
        )
        dish_id = dish.id

    llm_server, llm_url = _BiryaniMockServer(dish_id).start()
    monkeypatch.setenv("OPENROUTER_BASE_URL", llm_url)
    get_settings.cache_clear()

    set_mcp_clock(lambda: OPEN_TIME)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: OPEN_TIME
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    try:
        tok = httpx.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 1000},
            timeout=5.0,
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Order veg biryani -> preview card with items, total, address, ETA; 0 orders
        r1 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "veg biryani under 300"},
            timeout=20.0,
        ).json()
        assert r1["pending_preview"] is not None
        assert r1["order"] is None
        first_conf_id = r1["pending_preview"]["confirmation_id"]
        assert r1["pending_preview"]["items"][0]["quantity"] == 1

        # 2. Unclear reply -> keeps preview, 0 orders
        r2 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "maybe"},
            timeout=20.0,
        ).json()
        assert r2["pending_preview"]["confirmation_id"] == first_conf_id
        assert r2["order"] is None

        # 3. Edit reply ("yes but make it two") -> re-previews with qty=2, new confirmation_id, 0 orders
        r3 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "yes but make it two"},
            timeout=20.0,
        ).json()
        assert r3["pending_preview"] is not None
        assert r3["pending_preview"]["confirmation_id"] != first_conf_id
        assert r3["pending_preview"]["items"][0]["quantity"] == 2
        assert r3["order"] is None

        # 4. No reply -> cancels preview, 0 orders
        r4 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "no"},
            timeout=20.0,
        ).json()
        assert r4["pending_preview"] is None
        assert r4["order"] is None
        with get_session_factory()() as s:
            assert s.query(Order).count() == 0

        # 5. Clear cart ("start over"), new preview, then clear "yes" -> places exactly 1 order
        httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "start over"},
            timeout=20.0,
        )
        r5 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "veg biryani under 300"},
            timeout=20.0,
        ).json()
        assert r5["pending_preview"] is not None
        r6 = httpx.post(
            f"{base}/chat",
            headers=hdr,
            json={"session_id": "p24-http", "message": "yes"},
            timeout=20.0,
        ).json()
        assert r6["order"] is not None
        assert r6["order"]["status"] == "PLACED"
        with get_session_factory()() as s:
            assert s.query(Order).count() == 1
    finally:
        srv.should_exit = True
        th.join(timeout=5)
        llm_server.shutdown()
        llm_server.server_close()
        reset_mcp_clock()
        get_engine().dispose()
        get_settings.cache_clear()
