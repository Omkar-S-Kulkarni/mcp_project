"""Tests for P31: SSE streaming, immediate slow-request progress, trace safety blocks, redaction, and reload restore."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'stream_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


@pytest.fixture
def live_stream_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str], None, None]:
    db_url = _seed_temp_db(tmp_path)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    fixed_now = datetime(2026, 6, 15, 13, 30, tzinfo=ZoneInfo("Asia/Kolkata"))

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("MCP_SERVER_URL", f"{base_url}/mcp")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-supersecretkey123456")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_groq-secret-value-for-redaction")
    get_settings.cache_clear()
    get_engine.cache_clear()

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: fixed_now
    set_mcp_clock(lambda: fixed_now)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=0.5)
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)

    try:
        yield base_url, db_url
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        app.dependency_overrides.clear()
        reset_mcp_clock()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()


class _SlowToolModel(BaseChatModel):
    """Fake model that delays before returning a tool call then a final reply."""

    delay_seconds: float = 0.45
    peanut_dish_id: str | None = None
    calls: int = Field(default=0)

    @property
    def _llm_type(self) -> str:
        return "fake-slow"

    def bind_tools(self, tools: Any, **kwargs: Any) -> _SlowToolModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("Async only")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        await asyncio.sleep(self.delay_seconds)
        if self.calls == 1 and self.peanut_dish_id:
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_peanut_1",
                        "name": "add_to_cart",
                        "args": {"dish_id": self.peanut_dish_id, "quantity": 1},
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=msg)])
        if self.calls == 1:
            msg = AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_search_1",
                        "name": "search_restaurants",
                        "args": {"query": "biryani", "max_price_inr": 300},
                    }
                ],
            )
            return ChatResult(generations=[ChatGeneration(message=msg)])
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content="Here is your safe veg biryani update."))
            ]
        )


def _parse_sse_events(
    raw_lines: list[tuple[float, str]],
) -> list[tuple[float, str, dict[str, Any]]]:
    events: list[tuple[float, str, dict[str, Any]]] = []
    cur_event = "message"
    cur_data: list[str] = []
    cur_ts = 0.0
    for ts, line in raw_lines:
        if line == "":
            if cur_data:
                events.append((cur_ts, cur_event, json.loads("\n".join(cur_data))))
                cur_event = "message"
                cur_data = []
        elif line.startswith("event:"):
            cur_event = line[6:].strip()
            cur_ts = ts
        elif line.startswith("data:"):
            cur_data.append(line[5:].strip())
            if cur_ts == 0.0:
                cur_ts = ts
    if cur_data:
        events.append((cur_ts, cur_event, json.loads("\n".join(cur_data))))
    return events


def test_stream_chat_slow_model_emits_immediate_progress_and_reload_restores(
    live_stream_server: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    base_url, db_url = live_stream_server

    # Pick a dish containing peanut to also exercise safety-block trace entry.
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        peanut_dish = next(
            (d for d in session.scalars(select(Dish)) if "peanut" in (d.allergens or [])),
            None,
        )
    engine.dispose()
    assert peanut_dish is not None

    monkeypatch.setattr(
        "backend.app.agent.service.build_model_router",
        lambda **kwargs: _SlowToolModel(delay_seconds=0.45, peanut_dish_id=peanut_dish.id),
    )

    async def _run() -> None:
        async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as client:
            tok_resp = await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500},
            )
            assert tok_resp.status_code == 200
            token = tok_resp.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            t0 = time.monotonic()
            raw_lines: list[tuple[float, str]] = []
            async with client.stream(
                "POST",
                "/chat/stream",
                headers=headers,
                json={"message": "add that peanut dish"},
            ) as resp:
                assert resp.status_code == 200
                assert "text/event-stream" in resp.headers.get("content-type", "")
                async for line in resp.aiter_lines():
                    raw_lines.append((time.monotonic() - t0, line))

            events = _parse_sse_events(raw_lines)
            event_names = [name for _, name, _ in events]
            assert "status" in event_names
            assert "tool" in event_names
            assert "token" in event_names
            assert "done" in event_names

            # Slow request must show initial progress immediately (< 0.25s vs 0.45s model sleep).
            first_status_ts = next(ts for ts, name, _ in events if name == "status")
            assert first_status_ts < 0.25

            tool_events = [payload for _, name, payload in events if name == "tool"]
            assert any(
                t["name"] == "add_to_cart"
                and (t["status"] == "blocked" or "ALLERGEN_BLOCKED" in t["summary"])
                for t in tool_events
            )

            done_payload = next(payload for _, name, payload in events if name == "done")
            sid = done_payload["session_id"]

            # Reload simulation: fetch persisted session history and verify trace + messages survived.
            hist_resp = await client.get(f"/chat/sessions/{sid}", headers=headers)
            assert hist_resp.status_code == 200
            hist = hist_resp.json()
            assert len(hist["messages"]) == 2
            assert hist["messages"][0]["role"] == "user"
            assert hist["messages"][1]["role"] == "assistant"
            assert len(hist["messages"][1]["tool_trace"]) >= 1

    asyncio.run(_run())


def test_stream_redacts_secrets_in_errors(
    live_stream_server: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    base_url, _ = live_stream_server

    def _failing_router(**kwargs: Any) -> Any:
        raise RuntimeError(
            "Upstream failed with key sk-or-v1-supersecretkey123456 and gsk_groq-secret-value-for-redaction"
        )

    monkeypatch.setattr("backend.app.agent.service.build_model_router", _failing_router)

    async def _run() -> None:
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
            tok_resp = await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 500},
            )
            assert tok_resp.status_code == 200
            token = tok_resp.json()["token"]

            raw_lines: list[tuple[float, str]] = []
            async with client.stream(
                "POST",
                "/chat/stream",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "veg biryani under 300"},
            ) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    raw_lines.append((0.0, line))

            joined = "\n".join(line for _, line in raw_lines)
            assert "sk-or-v1-supersecretkey123456" not in joined
            assert "gsk_groq-secret-value-for-redaction" not in joined
            assert token not in joined
            events = _parse_sse_events(raw_lines)
            assert any(name == "error" for _, name, _ in events)

    asyncio.run(_run())
