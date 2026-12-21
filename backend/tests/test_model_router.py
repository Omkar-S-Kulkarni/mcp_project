"""P20 tests: resilient model router, Groq fallback, Retry-After, arg repair, step limit, record/replay, and telemetry."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from backend.app.agent.benchmark import (
    ModelBenchmarkResult,
    discover_free_tool_calling_models,
    select_best_model,
)
from backend.app.agent.graph import build_genie_graph
from backend.app.agent.router import (
    ProviderSpec,
    ResilientModelRouter,
    TurnTelemetryAccumulator,
)
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.errors import AppError
from backend.app.db.models import Dish, Order
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.observability import StructuredJsonFormatter
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p20.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


class _MockOpenAICompatServer:
    """Minimal local OpenAI-compatible chat completions server to exercise real ChatOpenAI HTTP fallback."""

    def __init__(self, *, mode: str, dish_id: str = "D1892") -> None:
        self.mode = mode  # "groq_ok" | "always_401" | "always_503"
        self.dish_id = dish_id
        self.requests_seen: int = 0
        port = _free_port()
        self.base_url = f"http://127.0.0.1:{port}/v1"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                outer.requests_seen += 1
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length else b"{}"
                req_json = json.loads(raw_body.decode("utf-8"))

                if outer.mode == "always_401":
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps(
                            {"error": {"message": "Invalid API key", "type": "auth"}}
                        ).encode()
                    )
                    return

                if outer.mode == "always_503":
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(
                        json.dumps({"error": {"message": "Service unavailable"}}).encode()
                    )
                    return

                # Drive search -> add_to_cart -> preview_order deterministically
                msgs = req_json.get("messages") or []
                tool_msgs = [m for m in msgs if m.get("role") == "tool"]
                if len(tool_msgs) == 0:
                    tool_call = {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "search_restaurants",
                            "arguments": json.dumps(
                                {
                                    "city": "Hyderabad",
                                    "dish_query": "biryani",
                                    "max_price_rupees": 300,
                                }
                            ),
                        },
                    }
                    choice_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [tool_call],
                    }
                elif len(tool_msgs) == 1:
                    tool_call = {
                        "id": "call_2",
                        "type": "function",
                        "function": {
                            "name": "add_to_cart",
                            "arguments": json.dumps({"dish_id": outer.dish_id, "quantity": 1}),
                        },
                    }
                    choice_msg = {"role": "assistant", "content": None, "tool_calls": [tool_call]}
                elif len(tool_msgs) == 2:
                    tool_call = {
                        "id": "call_3",
                        "type": "function",
                        "function": {
                            "name": "preview_order",
                            "arguments": json.dumps({}),
                        },
                    }
                    choice_msg = {"role": "assistant", "content": None, "tool_calls": [tool_call]}
                else:
                    choice_msg = {"role": "assistant", "content": "Preview is ready."}

                body = {
                    "id": f"chatcmpl-{outer.requests_seen}",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": req_json.get("model", "llama-3.3-70b-versatile"),
                    "choices": [{"index": 0, "message": choice_msg, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        self._server = HTTPServer(("127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _MockOpenAICompatServer:
        self._thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)


class _RateLimitResponse:
    def __init__(self, status_code: int, retry_after: str | None = None) -> None:
        self.status_code = status_code
        self.headers = {"Retry-After": retry_after} if retry_after is not None else {}


class _FakeHttpError(Exception):
    def __init__(self, message: str, status_code: int, retry_after: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = _RateLimitResponse(status_code, retry_after)


class _FakeChatModel(BaseChatModel):
    responses: list[Any]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        idx = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        item = self.responses[idx]
        if isinstance(item, Exception):
            raise item
        return ChatResult(generations=[ChatGeneration(message=item)])


def test_bad_primary_key_falls_back_to_groq_and_both_down_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("LLM_MODE", "live")
    get_settings.cache_clear()
    get_engine.cache_clear()
    set_mcp_clock(lambda: OPEN_TIME)

    with get_session_factory()() as session:
        veg_biryani = next(
            d
            for d in session.scalars(select(Dish)).all()
            if d.veg_type == "veg" and "biryani" in d.name.lower() and d.price_paise <= 30000
        )
        tok = create_eval_user_and_token(
            session, EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=500)
        )

    with (
        _MockOpenAICompatServer(mode="always_401") as bad_primary,
        _MockOpenAICompatServer(mode="groq_ok", dish_id=veg_biryani.id) as groq_fallback,
    ):
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-bad-primary-key")
        monkeypatch.setenv("OPENROUTER_MODEL", "scaledown/toolcall-fast:free")
        monkeypatch.setenv("OPENROUTER_BASE_URL", bad_primary.base_url)
        monkeypatch.setenv("GROQ_API_KEY", "gsk_valid_fallback_key")
        monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
        monkeypatch.setenv("GROQ_BASE_URL", groq_fallback.base_url)
        get_settings.cache_clear()

        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        monkeypatch.setenv("MCP_SERVER_URL", f"{base_url}/mcp")
        get_settings.cache_clear()
        config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                try:
                    if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)

            # 1) Bad primary key -> Groq fallback succeeds end-to-end
            chat_res = httpx.post(
                f"{base_url}/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "veg biryani under ₹300"},
                timeout=20.0,
            )
            assert chat_res.status_code == 200, chat_res.text
            body = chat_res.json()
            assert body["pending_preview"] is not None
            assert body["llm_telemetry"]["provider"] == "groq"
            assert body["llm_telemetry"]["fallback_used"] is True
            assert body["llm_telemetry"]["total_tokens"] > 0
            assert bad_primary.requests_seen >= 1
            assert groq_fallback.requests_seen >= 3

            # Confirm places the order cleanly
            conf_res = httpx.post(
                f"{base_url}/chat/confirm",
                headers={"Authorization": f"Bearer {tok}"},
                json={"session_id": body["session_id"], "confirmed": True},
                timeout=20.0,
            )
            assert conf_res.status_code == 200
            assert conf_res.json()["order"]["status"] == "PLACED"

            # 2) Both providers down -> clear 503 LLM_UNAVAILABLE and zero new/partial orders
            groq_fallback.mode = "always_503"
            down_res = httpx.post(
                f"{base_url}/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "order another dosa"},
                timeout=20.0,
            )
            assert down_res.status_code == 503
            down_body = down_res.json()
            assert down_body["code"] == "LLM_UNAVAILABLE"
            assert "no order was placed" in down_body["message"].lower()
            with get_session_factory()() as session:
                assert session.scalar(select(func.count(Order.id))) == 1
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            reset_mcp_clock()
            get_engine().dispose()
            get_engine.cache_clear()
            get_settings.cache_clear()


def test_retry_after_honored_and_long_retry_fails_over(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="twiggy.llm")
    sleeps: list[float] = []

    async def _fake_sleep(sec: float) -> None:
        sleeps.append(sec)

    primary = ProviderSpec("openrouter", "http://x", "sk-or-secret-key-1234", "m1:free", True)
    fallback = ProviderSpec("groq", "http://y", "gsk_secret_key_5678", "llama-3.3-70b", True)

    # Short Retry-After (0.5s <= 2.0s): sleeps 0.5s and succeeds on primary without fallback
    m_primary = _FakeChatModel(
        responses=[
            _FakeHttpError("HTTP 429 rate limited", 429, retry_after="0.5"),
            AIMessage(
                content="Found it!",
                usage_metadata={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
            ),
        ]
    )
    m_fallback = _FakeChatModel(responses=[AIMessage(content="from groq")])
    tel = TurnTelemetryAccumulator()
    router = ResilientModelRouter(
        providers=[primary, fallback],
        max_retry_after_seconds=2.0,
        model_factory=lambda spec: m_primary if spec.name == "openrouter" else m_fallback,
        sleep_fn=_fake_sleep,
        telemetry=tel,
        secrets_to_mask=("sk-or-secret-key-1234", "gsk_secret_key_5678"),
    )
    msg = asyncio.run(router.ainvoke([HumanMessage(content="hi")]))
    assert msg.content == "Found it!"
    assert sleeps == [0.5]
    assert m_fallback.calls == 0
    assert tel.to_schema() is not None
    assert tel.to_schema().fallback_used is False  # type: ignore[union-attr]

    # Long Retry-After (30s > 2.0s) or malformed tool call: skips long wait & falls back to Groq
    sleeps.clear()
    m_primary_long = _FakeChatModel(
        responses=[_FakeHttpError("HTTP 429 rate limited", 429, retry_after="30")]
    )
    m_fallback_ok = _FakeChatModel(
        responses=[
            AIMessage(
                content="Groq took over",
                usage_metadata={"input_tokens": 40, "output_tokens": 12, "total_tokens": 52},
            )
        ]
    )
    tel2 = TurnTelemetryAccumulator()
    router2 = ResilientModelRouter(
        providers=[primary, fallback],
        max_retry_after_seconds=2.0,
        model_factory=lambda spec: m_primary_long if spec.name == "openrouter" else m_fallback_ok,
        sleep_fn=_fake_sleep,
        telemetry=tel2,
        secrets_to_mask=("sk-or-secret-key-1234", "gsk_secret_key_5678"),
    )
    msg2 = asyncio.run(router2.ainvoke([HumanMessage(content="hi")]))
    assert msg2.content == "Groq took over"
    assert sleeps == []
    assert tel2.to_schema() is not None
    assert tel2.to_schema().fallback_used is True  # type: ignore[union-attr]

    # Verify structured LLM log includes token/latency/cost fields and redacts secrets
    llm_records = [r for r in caplog.records if r.name == "twiggy.llm"]
    assert llm_records
    fmt = StructuredJsonFormatter()
    formatted = fmt.format(llm_records[-1])
    parsed = json.loads(formatted)
    assert parsed["provider"] == "groq"
    assert parsed["total_tokens"] == 52
    assert "latency_ms" in parsed
    assert "actual_cost_usd" in parsed
    assert "list_price_equivalent_usd" in parsed
    assert "sk-or-secret-key-1234" not in formatted


def test_argument_validation_one_repair_attempt_and_step_limit() -> None:
    class _AddArgs(BaseModel):
        dish_id: str = Field(min_length=1)
        quantity: int = Field(ge=1, le=50)

    class _Empty(BaseModel):
        pass

    invoked: list[dict[str, Any]] = []

    def _add(dish_id: str, quantity: int) -> str:
        invoked.append({"dish_id": dish_id, "quantity": quantity})
        return json.dumps({"item_count": quantity, "subtotal_paise": 20000})

    tools = [
        StructuredTool.from_function(
            func=_add, name="add_to_cart", description="add", args_schema=_AddArgs
        ),
        StructuredTool.from_function(
            func=lambda: "{}", name="place_order", description="place", args_schema=_Empty
        ),
    ]

    # 1) Invalid args (-5) -> INVALID_TOOL_ARGS -> model repairs once (quantity=2) -> succeeds
    repair_model = _FakeChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_to_cart",
                        "args": {"dish_id": "D0001", "quantity": -5},
                        "id": "c1",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "add_to_cart", "args": {"dish_id": "D0001", "quantity": 2}, "id": "c2"}
                ],
            ),
            AIMessage(content="Added 2 to cart."),
        ]
    )
    graph = build_genie_graph(
        model=repair_model, mcp_tools=tools, checkpointer=InMemorySaver(), max_steps=6
    )
    res = asyncio.run(
        graph.ainvoke(
            {
                "messages": [HumanMessage(content="add 2")],
                "user_context": "veg",
                "tool_trace": [],
                "agent_steps": 0,
                "repair_attempts": 0,
            },
            config={"configurable": {"thread_id": "repair-1"}},
        )
    )
    assert invoked == [{"dish_id": "D0001", "quantity": 2}]
    assert res["tool_trace"][0]["status"] == "repair"
    assert res["tool_trace"][1]["status"] == "ok"

    # 2) Step limit stops infinite tool-calling loop cleanly
    loop_model = _FakeChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_to_cart",
                        "args": {"dish_id": "D0001", "quantity": 1},
                        "id": f"c{i}",
                    }
                ],
            )
            for i in range(10)
        ]
    )
    graph_limited = build_genie_graph(
        model=loop_model, mcp_tools=tools, checkpointer=InMemorySaver(), max_steps=2
    )
    res_lim = asyncio.run(
        graph_limited.ainvoke(
            {
                "messages": [HumanMessage(content="loop")],
                "user_context": "veg",
                "tool_trace": [],
                "agent_steps": 0,
                "repair_attempts": 0,
            },
            config={"configurable": {"thread_id": "limit-1"}},
        )
    )
    assert "step limit" in res_lim["messages"][-1].content.lower()
    assert res_lim["agent_steps"] == 2


def test_record_and_replay_mode_deterministic(tmp_path: Path) -> None:
    rec_path = tmp_path / "recordings.json"
    spec = ProviderSpec(
        "openrouter", "http://x", "sk-or-test", "scaledown/toolcall-fast:free", True
    )
    live_model = _FakeChatModel(
        responses=[
            AIMessage(
                content="Recorded reply",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )
        ]
    )

    # Record turn
    r_record = ResilientModelRouter(
        providers=[spec],
        mode="record",
        record_path=rec_path,
        model_factory=lambda _s: live_model,
    )
    out1 = asyncio.run(r_record.ainvoke([HumanMessage(content="hello")]))
    assert out1.content == "Recorded reply"
    assert rec_path.exists()

    # Replay turn with NO providers configured -> still returns identical recorded message
    r_replay = ResilientModelRouter(
        providers=[],
        mode="replay",
        record_path=rec_path,
    )
    out2 = asyncio.run(r_replay.ainvoke([HumanMessage(content="hello")]))
    assert out2.content == "Recorded reply"

    # Missing prompt in replay mode -> clean 503 LLM_REPLAY_MISS
    with pytest.raises(AppError) as miss:
        asyncio.run(r_replay.ainvoke([HumanMessage(content="unrecorded prompt")]))
    assert miss.value.code == "LLM_REPLAY_MISS"


def test_model_discovery_and_benchmark_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "data": [
                    {
                        "id": "paid/model",
                        "pricing": {"prompt": "0.001", "completion": "0.002"},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "free/no-tools:free",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["temperature"],
                    },
                    {
                        "id": "free/tool-a:free",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "free/tool-b:free",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools"],
                    },
                ]
            }

    monkeypatch.setattr(httpx, "get", lambda *_args, **_kwargs: _FakeResp())
    found = discover_free_tool_calling_models()
    assert found == ["free/tool-a:free", "free/tool-b:free"]

    winner = select_best_model(
        [
            ModelBenchmarkResult("m-slow", 10, 10, 0, 1.0, 4500.0, 4600.0, 1000, 0.0, 0.001),
            ModelBenchmarkResult("m-fast", 10, 10, 0, 1.0, 2100.0, 2200.0, 800, 0.0, 0.001),
            ModelBenchmarkResult("m-flaky", 10, 7, 3, 0.7, 900.0, 950.0, 600, 0.0, 0.001),
        ]
    )
    assert winner is not None and winner.model == "m-fast"
