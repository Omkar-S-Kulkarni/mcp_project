"""Tests for P38: spoken 'yes' uses the same confirmation gate with visible preview."""

from __future__ import annotations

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
from backend.app.db.models import Dish, Order, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'voice_test.db').as_posix()}"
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
def voice_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str], None, None]:
    db_url = _seed_temp_db(tmp_path)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    fixed_now = datetime(2026, 6, 15, 13, 30, tzinfo=ZoneInfo("Asia/Kolkata"))

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("MCP_SERVER_URL", f"{base_url}/mcp")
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
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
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


class _VoiceOrderModel(BaseChatModel):
    dish_id: str
    step: int = Field(default=0)

    @property
    def _llm_type(self) -> str:
        return "fake-voice"

    def bind_tools(self, tools: Any, **kwargs: Any) -> _VoiceOrderModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.step += 1
        if self.step == 1:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "v_add",
                                    "name": "add_to_cart",
                                    "args": {"dish_id": self.dish_id, "quantity": 1},
                                }
                            ],
                        )
                    )
                ]
            )
        if self.step == 2:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[{"id": "v_prev", "name": "preview_order", "args": {}}],
                        )
                    )
                ]
            )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="Preview ready."))])


def test_spoken_yes_uses_same_confirmation_gate_with_visible_preview(
    voice_server: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    base_url, db_url = voice_server
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        rest = session.scalar(
            select(Restaurant).where(Restaurant.city == "Hyderabad", Restaurant.is_open.is_(True))
        )
        assert rest is not None
        dish = session.scalar(
            select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg")
        )
        assert dish is not None
        dish_id = dish.id
    engine.dispose()

    monkeypatch.setattr(
        "backend.app.agent.service.build_model_router",
        lambda **kwargs: _VoiceOrderModel(dish_id=dish_id),
    )

    with httpx.Client(base_url=base_url, timeout=20.0) as client:
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 1000},
        ).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        # 1) Spoken transcript creates visible preview, zero orders placed yet.
        r1 = client.post(
            "/chat/stream",
            headers=headers,
            json={"message": "veg biryani under 300"},
        )
        assert r1.status_code == 200
        done1 = json.loads(
            [line[5:].strip() for line in r1.text.splitlines() if line.startswith("data:")][-1]
        )
        sid = done1["session_id"]
        assert done1["pending_preview"] is not None
        assert done1["order"] is None

        # 2) Spoken "yes" through the same stream endpoint triggers the confirmation gate and places the order.
        r2 = client.post(
            "/chat/stream",
            headers=headers,
            json={"message": "yes", "session_id": sid},
        )
        assert r2.status_code == 200
        done2 = json.loads(
            [line[5:].strip() for line in r2.text.splitlines() if line.startswith("data:")][-1]
        )
        assert done2["order"] is not None
        assert done2["order"]["status"] == "PLACED"

    eng2 = make_engine(db_url)
    with sessionmaker(bind=eng2)() as s:
        assert len(list(s.scalars(select(Order)))) == 1
    eng2.dispose()
