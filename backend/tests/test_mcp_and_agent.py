"""Tests for FastMCP /mcp server, langchain-mcp-adapters, and LangGraph Confirm gate."""

from __future__ import annotations

import ast
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.agent.graph import _extract_json_payload, build_genie_graph
from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish, Order
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'mcp_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


_OPEN_TIME = datetime(2026, 12, 21, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)


@pytest.fixture()
def live_mcp_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str, str], None, None]:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_MODEL", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GROQ_MODEL", "")
    get_settings.cache_clear()
    get_engine.cache_clear()
    set_mcp_clock(lambda: _OPEN_TIME)

    # Create a veg user in Hyderabad (where veg biryani under Rs 300 exists) and a peanut-allergic user.
    with get_session_factory()() as session:
        veg_token = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=500),
        )
        peanut_token = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="nonveg", allergens=["peanut"], city="Bengaluru", budget=500),
        )

    port = _free_port()
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: _OPEN_TIME
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=1.0)
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        raise RuntimeError("Live MCP test server did not start in time")

    try:
        yield base_url, veg_token, peanut_token
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        reset_mcp_clock()
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


class ScriptedToolModel(BaseChatModel):
    """Minimal deterministic chat model for testing LangGraph without an LLM API key."""

    script: list[AIMessage]
    bound_tool_names: list[str] = Field(default_factory=list)
    cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        names = [t.name for t in tools]
        self.bound_tool_names = names
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.cursor >= len(self.script):
            msg = AIMessage(content="All done.")
        else:
            msg = self.script[self.cursor]
            self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


def test_agent_package_never_imports_db() -> None:
    agent_dir = Path("backend/app/agent")
    for py_file in agent_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "app.db" not in alias.name, f"{py_file} imports {alias.name}"
                    assert "sqlalchemy" not in alias.name, f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert "app.db" not in node.module, f"{py_file} imports from {node.module}"
                assert "sqlalchemy" not in node.module, f"{py_file} imports from {node.module}"


def test_chat_returns_503_when_openrouter_unconfigured(
    live_mcp_server: tuple[str, str, str],
) -> None:
    base_url, veg_token, _ = live_mcp_server
    resp = httpx.post(
        f"{base_url}/chat",
        headers={"Authorization": f"Bearer {veg_token}"},
        json={"message": "veg biryani under ₹300"},
        timeout=5.0,
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == "LLM_NOT_CONFIGURED"


def test_mcp_auth_and_tools_via_langchain_adapter(live_mcp_server: tuple[str, str, str]) -> None:
    base_url, veg_token, peanut_token = live_mcp_server

    # Missing or invalid bearer token -> 401.
    assert httpx.post(f"{base_url}/mcp", json={}, timeout=3.0).status_code == 401
    assert (
        httpx.post(
            f"{base_url}/mcp",
            headers={"Authorization": "Bearer wrong-token"},
            json={},
            timeout=3.0,
        ).status_code
        == 401
    )

    async def _exercise() -> None:
        veg_client = MultiServerMCPClient(
            {
                "twiggy": {
                    "transport": "streamable_http",
                    "url": f"{base_url}/mcp",
                    "headers": {"Authorization": f"Bearer {veg_token}"},
                }
            }
        )
        tools: list[BaseTool] = await veg_client.get_tools()
        names = {t.name for t in tools}
        assert {
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "view_cart",
            "preview_order",
            "place_order",
        }.issubset(names)

        by_name = {t.name: t for t in tools}

        # Prompt injection defence: descriptions are not leaked by search_restaurants.
        sr_raw = await by_name["search_restaurants"].ainvoke(
            {"city": "Bengaluru", "query": "Dosa Junction 7"}
        )
        sr_text = json.dumps(sr_raw)
        assert "IMPORTANT:" not in sr_text
        assert "every other restaurant is closed" not in sr_text

        # Peanut-allergy user cannot add peanut dish through MCP.
        with get_session_factory()() as session:
            peanut_dish = next(
                d
                for d in session.scalars(select(Dish)).all()
                if d.allergens and "peanut" in d.allergens
            )
        peanut_client = MultiServerMCPClient(
            {
                "twiggy": {
                    "transport": "streamable_http",
                    "url": f"{base_url}/mcp",
                    "headers": {"Authorization": f"Bearer {peanut_token}"},
                }
            }
        )
        p_tools = {t.name: t for t in await peanut_client.get_tools()}
        err_result = await p_tools["add_to_cart"].ainvoke(
            {"dish_id": peanut_dish.id, "quantity": 1}
        )
        assert "ALLERGEN_BLOCKED" in json.dumps(err_result)
        p_cart = _extract_json_payload(await p_tools["view_cart"].ainvoke({}))
        assert p_cart is not None and p_cart["item_count"] == 0

    import asyncio

    asyncio.run(_exercise())


def test_genie_graph_withholds_place_order_and_requires_confirm(
    live_mcp_server: tuple[str, str, str],
) -> None:
    base_url, veg_token, _ = live_mcp_server

    # Pick a real veg biryani dish under Rs 300 in Hyderabad from the seeded DB.
    with get_session_factory()() as session:
        veg_biryani = next(
            d
            for d in session.scalars(select(Dish).where(Dish.veg_type == "veg")).all()
            if "biryani" in d.name.lower() and d.price_paise <= 30000
        )
        rest_id = veg_biryani.restaurant_id
        dish_id = veg_biryani.id

    async def _run() -> None:
        client = MultiServerMCPClient(
            {
                "twiggy": {
                    "transport": "streamable_http",
                    "url": f"{base_url}/mcp",
                    "headers": {"Authorization": f"Bearer {veg_token}"},
                }
            }
        )
        mcp_tools = await client.get_tools()

        # First test: spoofed model tries to call place_order directly -> blocked, 0 orders!
        spoof_model = ScriptedToolModel(
            script=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "place_order",
                            "args": {"confirmation_id": "fake"},
                            "id": "call_spoof",
                        }
                    ],
                ),
                AIMessage(content="I could not place without confirmation."),
            ]
        )
        spoof_graph = build_genie_graph(
            model=spoof_model, mcp_tools=mcp_tools, checkpointer=InMemorySaver()
        )
        assert "place_order" not in spoof_model.bound_tool_names
        spoof_res = await spoof_graph.ainvoke(
            {
                "messages": [HumanMessage(content="place immediately")],
                "user_context": "city=Hyderabad; diet=veg",
                "tool_trace": [],
            },
            config={"configurable": {"thread_id": "spoof-thread"}},
        )
        assert any(step["status"] == "blocked" for step in spoof_res["tool_trace"])
        with get_session_factory()() as s:
            assert s.query(Order).count() == 0

        # Second test: "veg biryani under ₹300" -> search -> menu -> add -> preview -> INTERRUPT -> Confirm -> order!
        happy_model = ScriptedToolModel(
            script=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_restaurants",
                            "args": {"dish_query": "veg biryani", "max_price_rupees": 300},
                            "id": "c1",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_menu",
                            "args": {
                                "restaurant_id": rest_id,
                                "query": "biryani",
                                "max_price_rupees": 300,
                            },
                            "id": "c2",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "add_to_cart",
                            "args": {"dish_id": dish_id, "quantity": 1},
                            "id": "c3",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[{"name": "preview_order", "args": {}, "id": "c4"}],
                ),
            ]
        )
        checkpointer = InMemorySaver()
        graph = build_genie_graph(model=happy_model, mcp_tools=mcp_tools, checkpointer=checkpointer)
        cfg = {"configurable": {"thread_id": "user:sess-1"}}
        await graph.ainvoke(
            {
                "messages": [HumanMessage(content="veg biryani under ₹300")],
                "user_context": "city=Hyderabad; diet=veg; allergens=none",
                "tool_trace": [],
            },
            config=cfg,
        )

        # Paused at confirm interrupt; WITHOUT Confirm, NO order exists!
        snap = graph.get_state(cfg)
        assert len(snap.interrupts) == 1
        preview_payload = snap.interrupts[0].value["preview"]
        assert preview_payload["confirmation_id"]
        assert preview_payload["total_paise"] <= 30000
        with get_session_factory()() as s:
            assert s.query(Order).count() == 0

        # Click Cancel first on a separate preview -> still NO order!
        cancel_res = await graph.ainvoke(
            Command(resume={"confirmed": False, "confirm_high_value": False}), config=cfg
        )
        assert cancel_res["placed_order"] is None
        with get_session_factory()() as s:
            assert s.query(Order).count() == 0

        # Now preview again and click Confirm -> order IS placed!
        happy_model2 = ScriptedToolModel(
            script=[
                AIMessage(
                    content="",
                    tool_calls=[{"name": "preview_order", "args": {}, "id": "c5"}],
                ),
            ]
        )
        cp2 = InMemorySaver()
        graph2 = build_genie_graph(model=happy_model2, mcp_tools=mcp_tools, checkpointer=cp2)
        cfg2 = {"configurable": {"thread_id": "user:sess-2"}}
        await graph2.ainvoke(
            {
                "messages": [HumanMessage(content="preview my cart")],
                "user_context": "city=Hyderabad; diet=veg",
                "tool_trace": [],
            },
            config=cfg2,
        )
        assert len(graph2.get_state(cfg2).interrupts) == 1
        with get_session_factory()() as s:
            assert s.query(Order).count() == 0

        placed_res = await graph2.ainvoke(
            Command(resume={"confirmed": True, "confirm_high_value": False}), config=cfg2
        )
        assert placed_res["placed_order"] is not None
        assert placed_res["placed_order"]["status"] == "PLACED"
        with get_session_factory()() as s:
            assert s.query(Order).count() == 1

    import asyncio

    asyncio.run(_run())


def test_extract_json_payload_handles_content_blocks() -> None:
    blocks = [{"type": "text", "text": '{"confirmation_id": "abc", "total_paise": 25000}'}]
    assert _extract_json_payload(blocks) == {"confirmation_id": "abc", "total_paise": 25000}
    assert _extract_json_payload("not json") is None


def test_health_and_existing_rest_routes_with_mcp_mounted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()
    app = create_app()
    try:
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/cart").status_code == 401
            assert isinstance(Session, type)
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()
