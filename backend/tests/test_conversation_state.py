"""P22 tests: persistent ChatSession/Message/LangGraph checkpoint, 8-turn edits, references, and summarization."""

from __future__ import annotations

import json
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
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.conversation import summarize_conversation_history
from backend.app.db.models import ChatSession, Message
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p22.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


class _ScriptedOpenAIServer:
    """OpenAI-compatible mock driving initial search turns deterministically."""

    def __init__(self) -> None:
        port = _free_port()
        self.base_url = f"http://127.0.0.1:{port}/v1"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                req = json.loads(raw.decode("utf-8"))
                msgs = req.get("messages") or []
                last_user = ""
                for m in reversed(msgs):
                    if m.get("role") == "user":
                        last_user = str(m.get("content") or "")
                        break
                has_tool_after_user = False
                for m in reversed(msgs):
                    if m.get("role") == "user":
                        break
                    if m.get("role") == "tool":
                        has_tool_after_user = True
                        break

                if not has_tool_after_user and "search" in last_user.lower():
                    q = "biryani" if "biryani" in last_user.lower() else "dosa"
                    choice_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_search_1",
                                "type": "function",
                                "function": {
                                    "name": "search_restaurants",
                                    "arguments": json.dumps(
                                        {"city": "Hyderabad", "dish_query": q, "limit": 8}
                                    ),
                                },
                            }
                        ],
                    }
                else:
                    choice_msg = {
                        "role": "assistant",
                        "content": "Here are the matching dishes. Pick one by number or name.",
                    }

                body = {
                    "id": "chatcmpl-p22",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": req.get("model", "scripted"),
                    "choices": [{"index": 0, "message": choice_msg, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 15, "total_tokens": 65},
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        self._server = HTTPServer(("127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _ScriptedOpenAIServer:
        self._thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)


def _start_uvicorn(port: int) -> tuple[uvicorn.Server, threading.Thread, str]:
    base_url = f"http://127.0.0.1:{port}"
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: OPEN_TIME
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return server, thread, base_url
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("Server failed to start")


def test_scripted_eight_turn_conversation_edits_and_restart_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("GROQ_API_KEY", "")
    set_mcp_clock(lambda: OPEN_TIME)

    with _ScriptedOpenAIServer() as llm_srv:
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-p22-scripted")
        monkeypatch.setenv("OPENROUTER_MODEL", "scripted/model:free")
        monkeypatch.setenv("OPENROUTER_BASE_URL", llm_srv.base_url)

        port1 = _free_port()
        monkeypatch.setenv("MCP_SERVER_URL", f"http://127.0.0.1:{port1}/mcp")
        get_settings.cache_clear()
        get_engine.cache_clear()

        with get_session_factory()() as session:
            tok_a = create_eval_user_and_token(
                session, EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=1000)
            )
            tok_b = create_eval_user_and_token(
                session, EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=1000)
            )

        srv1, th1, base1 = _start_uvicorn(port1)
        sid = "p22-8turn-session"
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}

        try:
            # Turn 1: Search veg biryani in Hyderabad
            t1 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "search veg biryani"},
                timeout=15.0,
            )
            assert t1.status_code == 200, t1.text
            assert t1.json()["cart"]["item_count"] == 0

            # Turn 2: Resolve 'the second one' -> adds 2nd search dish to cart
            t2 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "add the second one"},
                timeout=15.0,
            )
            assert t2.status_code == 200, t2.text
            c2 = t2.json()["cart"]
            assert c2["item_count"] == 1
            second_dish_id = c2["items"][0]["dish_id"]

            # Turn 3: Resolve 'make it two' -> updates quantity to 2
            t3 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "make it two"},
                timeout=15.0,
            )
            assert t3.status_code == 200, t3.text
            c3 = t3.json()["cart"]
            assert c3["item_count"] == 2
            assert c3["items"][0]["dish_id"] == second_dish_id
            assert c3["items"][0]["quantity"] == 2

            # Turn 4: Change delivery address -> preview reflects new address
            t4 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={
                    "session_id": sid,
                    "message": "change address to 42 Jubilee Hills, Hyderabad",
                },
                timeout=15.0,
            )
            assert t4.status_code == 200, t4.text
            assert t4.json()["pending_preview"]["delivery_address"] == "42 Jubilee Hills, Hyderabad"

            # Turn 5: Swap 'it' for 'dosa' -> removes biryani, adds dosa (qty=2), updates preview
            t5 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "swap it for dosa"},
                timeout=15.0,
            )
            assert t5.status_code == 200, t5.text
            c5 = t5.json()["cart"]
            assert c5["item_count"] == 2
            dosa_dish_id = c5["items"][0]["dish_id"]
            assert dosa_dish_id != second_dish_id
            assert "dosa" in c5["items"][0]["name"].lower()

            # Turn 6: Remove 'it' -> cart is empty
            t6 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "remove it"},
                timeout=15.0,
            )
            assert t6.status_code == 200, t6.text
            assert t6.json()["cart"]["item_count"] == 0

            # Turn 7: Re-add 'the first one' from recent search + start over clears cleanly
            t7 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "add the first one"},
                timeout=15.0,
            )
            assert t7.status_code == 200, t7.text
            assert t7.json()["cart"]["item_count"] == 1
            first_dosa_id = t7.json()["cart"]["items"][0]["dish_id"]

            # Turn 8: 'start over' clears cart, then 'add the first one' + Confirm places order
            t8 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "start over"},
                timeout=15.0,
            )
            assert t8.status_code == 200, t8.text
            assert t8.json()["cart"]["item_count"] == 0
            assert t8.json()["pending_preview"] is None

            # Verify persisted ChatSession + 16 Message rows + cross-user isolation
            sess_list = httpx.get(f"{base1}/chat/sessions", headers=hdr_a, timeout=5.0)
            assert sess_list.status_code == 200
            assert sess_list.json()[0]["session_id"] == sid
            sess_detail = httpx.get(f"{base1}/chat/sessions/{sid}", headers=hdr_a, timeout=5.0)
            assert sess_detail.status_code == 200
            assert len(sess_detail.json()["messages"]) == 16  # 8 user + 8 assistant

            assert (
                httpx.get(f"{base1}/chat/sessions/{sid}", headers=hdr_b, timeout=5.0).status_code
                == 404
            )

            # Re-add first dosa, confirm, and place an order before server restart
            t9 = httpx.post(
                f"{base1}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "add the first one"},
                timeout=15.0,
            )
            assert t9.json()["cart"]["items"][0]["dish_id"] == first_dosa_id
            conf = httpx.post(
                f"{base1}/chat/confirm",
                headers=hdr_a,
                json={"session_id": sid, "confirmed": True},
                timeout=15.0,
            )
            assert conf.status_code == 200
            assert conf.json()["order"]["status"] == "PLACED"
        finally:
            srv1.should_exit = True
            th1.join(timeout=5)
            get_engine().dispose()
            get_engine.cache_clear()
            get_settings.cache_clear()

        # Simulate full server restart on a new port with same persistent DB & checkpoint tables!
        port2 = _free_port()
        monkeypatch.setenv("MCP_SERVER_URL", f"http://127.0.0.1:{port2}/mcp")
        get_settings.cache_clear()
        get_engine.cache_clear()
        srv2, th2, base2 = _start_uvicorn(port2)
        try:
            # 'same again' in a restarted server restores the exact previously ordered dish!
            after_restart = httpx.post(
                f"{base2}/chat",
                headers=hdr_a,
                json={"session_id": sid, "message": "same again"},
                timeout=15.0,
            )
            assert after_restart.status_code == 200, after_restart.text
            c_restored = after_restart.json()["cart"]
            assert c_restored["item_count"] == 1
            assert c_restored["items"][0]["dish_id"] == first_dosa_id
            assert (
                after_restart.json()["pending_preview"]["delivery_address"]
                == "42 Jubilee Hills, Hyderabad"
            )

            # Verify DB has persisted ChatSession and Messages
            with get_session_factory()() as verify_sess:
                row = verify_sess.get(ChatSession, sid)
                assert row is not None
                msg_count = len(
                    verify_sess.scalars(select(Message).where(Message.session_id == sid)).all()
                )
                assert msg_count >= 18
        finally:
            srv2.should_exit = True
            th2.join(timeout=5)
            reset_mcp_clock()
            get_engine().dispose()
            get_engine.cache_clear()
            get_settings.cache_clear()


def test_long_history_summarization_preserves_tool_pairing() -> None:
    msgs: list[Any] = []
    for i in range(6):
        msgs.append(HumanMessage(content=f"Turn {i} user message"))
        msgs.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "search_restaurants", "args": {}, "id": f"tc_{i}"}],
            )
        )
        msgs.append(ToolMessage(content="{}", tool_call_id=f"tc_{i}", name="search_restaurants"))
        msgs.append(AIMessage(content=f"Turn {i} assistant reply"))

    summary, recent = summarize_conversation_history(
        msgs, max_recent_messages=8, max_summary_chars=500
    )
    assert summary is not None
    assert "Earlier conversation summary" in summary
    assert len(summary) <= 560
    assert len(recent) <= 10
    # First message in `recent` must never be an orphaned ToolMessage
    assert not isinstance(recent[0], ToolMessage)
