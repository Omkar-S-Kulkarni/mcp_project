"""Tests for P32: authenticated live order tracking SSE and duplicate-free reconnect."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'live_tracking.db').as_posix()}"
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
def tracking_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str, list[datetime]], None, None]:
    db_url = _seed_temp_db(tmp_path)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    clock_box = [datetime(2026, 6, 15, 8, 0, tzinfo=UTC)]

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("MCP_SERVER_URL", f"{base_url}/mcp")
    monkeypatch.setenv("ORDER_STAGE_SECONDS", "0,5,10,15,20")
    get_settings.cache_clear()
    get_engine.cache_clear()

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    set_mcp_clock(lambda: clock_box[0])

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
        yield base_url, db_url, clock_box
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        app.dependency_overrides.clear()
        reset_mcp_clock()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()


def _parse_sse(raw_lines: list[str]) -> list[tuple[str | None, str, dict[str, Any]]]:
    events: list[tuple[str | None, str, dict[str, Any]]] = []
    ev_id: str | None = None
    ev_name = "message"
    data_lines: list[str] = []
    for line in raw_lines:
        if line == "":
            if data_lines:
                events.append((ev_id, ev_name, json.loads("\n".join(data_lines))))
                ev_id = None
                ev_name = "message"
                data_lines = []
        elif line.startswith("id:"):
            ev_id = line[3:].strip()
        elif line.startswith("event:"):
            ev_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if data_lines:
        events.append((ev_id, ev_name, json.loads("\n".join(data_lines))))
    return events


def _place_test_order(client: httpx.Client, db_url: str) -> tuple[dict[str, str], str]:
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

    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    add_resp = client.post("/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": 1})
    assert add_resp.status_code == 200
    prev_resp = client.post(
        "/orders/preview", headers=headers, json={"delivery_address": "12 Jubilee Hills"}
    )
    assert prev_resp.status_code == 200
    conf_id = prev_resp.json()["confirmation_id"]
    place_resp = client.post(
        "/orders",
        headers=headers,
        json={"confirmation_id": conf_id, "delivery_address": "12 Jubilee Hills"},
    )
    assert place_resp.status_code == 201
    return headers, place_resp.json()["order_id"]


def test_order_events_requires_auth_and_owner_isolation(
    tracking_server: tuple[str, str, list[datetime]],
) -> None:
    base_url, db_url, _ = tracking_server
    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        _, order_id = _place_test_order(client, db_url)

        # Unauthenticated -> 401
        r_unauth = client.get(f"/orders/{order_id}/events")
        assert r_unauth.status_code == 401

        # Different user -> 404
        other_tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 500},
        ).json()["token"]
        r_other = client.get(
            f"/orders/{order_id}/events",
            headers={"Authorization": f"Bearer {other_tok}"},
        )
        assert r_other.status_code == 404


def test_live_order_sse_streams_all_five_states_and_reconnects_without_duplicates(
    tracking_server: tuple[str, str, list[datetime]],
) -> None:
    base_url, db_url, clock_box = tracking_server
    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        headers, order_id = _place_test_order(client, db_url)

    async def _run_live_and_reconnect() -> None:
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as aclient:
            # 1) Connect at PLACED, advance clock one stage at a time, collect all 5 live.
            collected: list[tuple[str | None, str, dict[str, Any]]] = []

            async def _advance_stages() -> None:
                for step_sec in (5, 10, 15, 20):
                    await asyncio.sleep(0.12)
                    clock_box[0] = datetime(2026, 6, 15, 8, 0, tzinfo=UTC) + timedelta(
                        seconds=step_sec
                    )

            adv_task = asyncio.create_task(_advance_stages())
            async with aclient.stream(
                "GET",
                f"/orders/{order_id}/events?poll_ms=50",
                headers=headers,
            ) as resp:
                assert resp.status_code == 200
                assert "text/event-stream" in resp.headers.get("content-type", "")
                buf: list[str] = []
                async for line in resp.aiter_lines():
                    buf.append(line)
                    if line == "":
                        collected.extend(_parse_sse(buf))
                        buf = []
                if buf:
                    collected.extend(_parse_sse(buf))
            await adv_task

            statuses = [
                payload["status"] for _, ev_name, payload in collected if ev_name == "order_status"
            ]
            assert statuses == [
                "PLACED",
                "ACCEPTED",
                "PREPARING",
                "OUT_FOR_DELIVERY",
                "DELIVERED",
            ]
            assert any(ev_name == "done" for _, ev_name, _ in collected)

            # 2) Reconnect with Last-Event-ID=ACCEPTED -> must emit ONLY PREPARING, OUT_FOR_DELIVERY, DELIVERED.
            reconnect_events: list[tuple[str | None, str, dict[str, Any]]] = []
            async with aclient.stream(
                "GET",
                f"/orders/{order_id}/events?poll_ms=50",
                headers={**headers, "Last-Event-ID": "ACCEPTED"},
            ) as resp2:
                assert resp2.status_code == 200
                raw2 = [line async for line in resp2.aiter_lines()]
            reconnect_events = _parse_sse(raw2)
            reconnected_statuses = [
                payload["status"]
                for _, ev_name, payload in reconnect_events
                if ev_name == "order_status"
            ]
            assert reconnected_statuses == ["PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
            assert any(ev_name == "done" for _, ev_name, _ in reconnect_events)

    asyncio.run(_run_live_and_reconnect())
