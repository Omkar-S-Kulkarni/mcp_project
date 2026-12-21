"""P06 tests: all 8 hardened FastMCP tools, schemas, annotations, errors, and lifecycle simulator."""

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
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.commerce import parse_stage_offsets, simulated_order_events
from backend.app.core.errors import AppError
from backend.app.db.models import Dish, Order
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, get_session_factory, make_engine
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token, resolve_user_from_token
from backend.app.services.cart import add_to_cart
from backend.app.services.orders import cancel_order, get_order_status, place_order, preview_order

EXPECTED_MCP_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 14, 0, tzinfo=IST).astimezone(UTC)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p06.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


@pytest.fixture()
def live_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str, str], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    with get_session_factory()() as session:
        tok_a = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=500),
        )
        tok_b = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=500),
        )

    port = _free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        raise RuntimeError("Live server failed to start")

    try:
        yield base_url, tok_a, tok_b
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_order_lifecycle_simulator_and_cancel_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("ORDER_STAGE_SECONDS", "0,15,45,90,150")
    get_settings.cache_clear()
    get_engine.cache_clear()

    assert parse_stage_offsets("0,15,45,90,150") == (0, 15, 45, 90, 150)
    assert parse_stage_offsets("bad") == (0, 15, 45, 90, 150)
    stages = [
        s
        for s, _ in simulated_order_events(
            placed_at=OPEN_TIME, now=OPEN_TIME + timedelta(seconds=95)
        )
    ]
    assert stages == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"]

    try:
        with get_session_factory()() as session:
            tok_a = create_eval_user_and_token(
                session, EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=500)
            )
            tok_b = create_eval_user_and_token(
                session, EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=500)
            )
            user_a = resolve_user_from_token(session, tok_a)
            user_b = resolve_user_from_token(session, tok_b)
            assert user_a is not None and user_b is not None

            # Order 1: advance through all 5 stages idempotently; cancel blocked in PREPARING.
            add_to_cart(session, user_a, dish_id="D0001", quantity=1, now=OPEN_TIME)
            p1 = preview_order(session, user_a, now=OPEN_TIME)
            o1 = place_order(session, user_a, confirmation_id=p1.confirmation_id, now=OPEN_TIME)
            assert o1.status == "PLACED"

            s_acc = get_order_status(
                session, user_a, o1.order_id, now=OPEN_TIME + timedelta(seconds=20)
            )
            assert s_acc.status == "ACCEPTED"
            assert [e.status for e in s_acc.events] == ["PLACED", "ACCEPTED"]

            # Re-reading at same timestamp does not duplicate events.
            s_acc2 = get_order_status(
                session, user_a, o1.order_id, now=OPEN_TIME + timedelta(seconds=25)
            )
            assert len(s_acc2.events) == 2

            # Another user cannot track or cancel order 1.
            with pytest.raises(AppError) as nf:
                get_order_status(
                    session, user_b, o1.order_id, now=OPEN_TIME + timedelta(seconds=25)
                )
            assert nf.value.code == "NOT_FOUND"

            # Cannot cancel once PREPARING.
            with pytest.raises(AppError) as cc:
                cancel_order(session, user_a, o1.order_id, now=OPEN_TIME + timedelta(seconds=50))
            assert cc.value.code == "CANNOT_CANCEL"

            s_del = get_order_status(
                session, user_a, o1.order_id, now=OPEN_TIME + timedelta(seconds=200)
            )
            assert s_del.status == "DELIVERED"
            assert [e.status for e in s_del.events] == [
                "PLACED",
                "ACCEPTED",
                "PREPARING",
                "OUT_FOR_DELIVERY",
                "DELIVERED",
            ]

            # Order 2: cancel succeeds in ACCEPTED and never advances afterward.
            add_to_cart(session, user_a, dish_id="D0001", quantity=1, now=OPEN_TIME)
            p2 = preview_order(session, user_a, now=OPEN_TIME)
            o2 = place_order(session, user_a, confirmation_id=p2.confirmation_id, now=OPEN_TIME)
            cancelled = cancel_order(
                session,
                user_a,
                o2.order_id,
                reason="Changed mind",
                now=OPEN_TIME + timedelta(seconds=20),
            )
            assert cancelled.status == "CANCELLED"
            assert cancelled.cancelled_at is not None

            still_cancelled = get_order_status(
                session, user_a, o2.order_id, now=OPEN_TIME + timedelta(seconds=300)
            )
            assert still_cancelled.status == "CANCELLED"
            assert session.query(Order).count() == 2
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_all_eight_mcp_tools_schemas_annotations_and_typed_errors(
    live_server: tuple[str, str, str],
) -> None:
    base_url, tok_a, tok_b = live_server

    # Missing or invalid token -> 401 directly (no 307 redirect).
    assert httpx.post(f"{base_url}/mcp", json={}, timeout=3.0).status_code == 401
    assert (
        httpx.post(
            f"{base_url}/mcp",
            headers={"Authorization": "Bearer invalid"},
            json={},
            timeout=3.0,
        ).status_code
        == 401
    )

    async def _run() -> None:
        transport_a = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        async with Client(transport_a) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}
            assert names == EXPECTED_MCP_TOOLS

            by_name = {t.name: t for t in tools}
            for tool in tools:
                assert isinstance(tool.inputSchema, dict)
                assert tool.inputSchema.get("type") == "object"
                assert isinstance(tool.outputSchema, dict), f"{tool.name} missing outputSchema"
                assert tool.outputSchema.get("type") == "object"
                assert tool.annotations is not None, f"{tool.name} missing annotations"

            assert by_name["search_restaurants"].annotations.readOnlyHint is True  # type: ignore[union-attr]
            assert by_name["get_menu"].annotations.readOnlyHint is True  # type: ignore[union-attr]
            assert by_name["view_cart"].annotations.readOnlyHint is True  # type: ignore[union-attr]
            assert by_name["place_order"].annotations.destructiveHint is True  # type: ignore[union-attr]
            assert by_name["cancel_order"].annotations.destructiveHint is True  # type: ignore[union-attr]

            # 1. search_restaurants (paginated, structuredContent)
            sr = await client.call_tool(
                "search_restaurants",
                {"dish_query": "veg biryani", "max_price_rupees": 300, "limit": 8, "offset": 0},
            )
            assert not sr.is_error
            assert sr.structured_content is not None
            rest = sr.structured_content["items"][0]

            # 2. get_menu
            gm = await client.call_tool(
                "get_menu",
                {"restaurant_id": rest["id"], "query": "veg biryani", "max_price_rupees": 300},
            )
            assert not gm.is_error
            assert gm.structured_content is not None
            dish = gm.structured_content["items"][0]

            # 3. add_to_cart
            ac = await client.call_tool("add_to_cart", {"dish_id": dish["id"], "quantity": 1})
            assert not ac.is_error
            assert ac.structured_content is not None
            assert ac.structured_content["item_count"] == 1

            # 4. view_cart
            vc = await client.call_tool("view_cart", {})
            assert not vc.is_error
            assert vc.structured_content is not None
            assert vc.structured_content["items"][0]["dish_id"] == dish["id"]

            # 5. preview_order
            po = await client.call_tool("preview_order", {})
            assert not po.is_error
            assert po.structured_content is not None
            conf_id = po.structured_content["confirmation_id"]
            assert po.structured_content["safety_receipt"]["all_passed"] is True

            # 6a. place_order with FAKE id fails with typed isError payload.
            fake = await client.call_tool(
                "place_order", {"confirmation_id": "fake-id-123"}, raise_on_error=False
            )
            assert fake.is_error is True
            err_payload: dict[str, Any] = json.loads(fake.content[0].text)  # type: ignore[union-attr]
            assert err_payload["code"] == "CONFIRMATION_INVALID"
            assert "fix_hint" in err_payload

            # 6b. place_order with real id succeeds.
            placed = await client.call_tool("place_order", {"confirmation_id": conf_id})
            assert not placed.is_error
            assert placed.structured_content is not None
            order_id = placed.structured_content["order_id"]
            assert placed.structured_content["status"] == "PLACED"

            # 7. track_order
            tracked = await client.call_tool("track_order", {"order_id": order_id})
            assert not tracked.is_error
            assert tracked.structured_content is not None
            assert tracked.structured_content["order_id"] == order_id

            # 8. cancel_order succeeds in PLACED; repeating cancel is idempotent (P12).
            cancelled = await client.call_tool(
                "cancel_order", {"order_id": order_id, "reason": "Test cancel"}
            )
            assert not cancelled.is_error
            assert cancelled.structured_content is not None
            assert cancelled.structured_content["status"] == "CANCELLED"
            assert cancelled.structured_content["remaining_eta_minutes"] == 0

            again = await client.call_tool(
                "cancel_order", {"order_id": order_id}, raise_on_error=False
            )
            assert again.is_error is False
            assert again.structured_content is not None
            assert again.structured_content["status"] == "CANCELLED"
            assert (
                again.structured_content["cancelled_at"]
                == cancelled.structured_content["cancelled_at"]
            )
            assert len(again.structured_content["events"]) == len(
                cancelled.structured_content["events"]
            )

        # User B cannot track or cancel User A's order via MCP.
        transport_b = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        async with Client(transport_b) as client_b:
            cross = await client_b.call_tool(
                "track_order", {"order_id": order_id}, raise_on_error=False
            )
            assert cross.is_error is True
            assert json.loads(cross.content[0].text)["code"] == "NOT_FOUND"  # type: ignore[union-attr]

    # Touch Dish to ensure dataset sanity inside test module.
    with get_session_factory()() as s:
        assert s.scalar(select(Dish)) is not None

    asyncio.run(_run())
