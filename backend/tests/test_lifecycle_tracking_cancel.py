"""P12 tests: lifecycle simulator, legal transitions, dev fast-forward, idempotent cancel, restart."""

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
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.commerce import (
    ORDER_LIFECYCLE_STAGES,
    compute_remaining_eta_minutes,
    is_legal_transition,
    next_lifecycle_stage,
)
from backend.app.db.models import Dish, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")
START_IST = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _seed_db(tmp_path: Path, name: str = "p12.db") -> str:
    db_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


def _place_one_order(
    client: TestClient, session: Session, *, city: str = "Bengaluru"
) -> tuple[dict[str, str], str]:
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": city, "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    rest = session.scalar(
        select(Restaurant).where(Restaurant.city == city, Restaurant.is_open.is_(True))
    )
    assert rest is not None
    dish = session.scalar(select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg"))
    assert dish is not None
    assert (
        client.post(
            "/cart/items", json={"dish_id": dish.id, "quantity": 1}, headers=headers
        ).status_code
        == 200
    )
    prev = client.post("/orders/preview", json={}, headers=headers)
    assert prev.status_code == 200
    placed = client.post(
        "/orders", json={"confirmation_id": prev.json()["confirmation_id"]}, headers=headers
    )
    assert placed.status_code == 201
    return headers, placed.json()["order_id"]


@pytest.fixture()
def lifecycle_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Session, list[datetime], str], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ORDER_STAGE_SECONDS", "0,15,45,90,150")
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    clock_box = [START_IST]

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    client = TestClient(app)
    try:
        yield client, session, clock_box, db_url
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_mcp_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str, list[datetime], str], None, None]:
    db_url = _seed_db(tmp_path, "p12_mcp.db")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ORDER_STAGE_SECONDS", "0,15,45,90,150")
    get_settings.cache_clear()
    get_engine.cache_clear()

    with get_session_factory()() as session:
        tok = create_eval_user_and_token(
            session, EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=1000)
        )
        rest = session.scalar(
            select(Restaurant).where(Restaurant.city == "Hyderabad", Restaurant.is_open.is_(True))
        )
        assert rest is not None
        dish = session.scalar(
            select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg")
        )
        assert dish is not None
        dish_id = dish.id

    clock_box = [START_IST]
    set_mcp_clock(lambda: clock_box[0])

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
        yield base_url, tok, clock_box, dish_id
    finally:
        reset_mcp_clock()
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_legal_transition_matrix_and_remaining_eta() -> None:
    # Legal edges
    for cur, nxt in [
        ("PLACED", "ACCEPTED"),
        ("PLACED", "CANCELLED"),
        ("ACCEPTED", "PREPARING"),
        ("ACCEPTED", "CANCELLED"),
        ("PREPARING", "OUT_FOR_DELIVERY"),
        ("OUT_FOR_DELIVERY", "DELIVERED"),
    ]:
        assert is_legal_transition(cur, nxt) is True

    # Illegal edges (skips, reversals, late cancels, post-terminal)
    for cur, nxt in [
        ("PLACED", "PREPARING"),
        ("PLACED", "OUT_FOR_DELIVERY"),
        ("PLACED", "DELIVERED"),
        ("ACCEPTED", "PLACED"),
        ("ACCEPTED", "DELIVERED"),
        ("PREPARING", "ACCEPTED"),
        ("PREPARING", "CANCELLED"),
        ("OUT_FOR_DELIVERY", "PREPARING"),
        ("OUT_FOR_DELIVERY", "CANCELLED"),
        ("DELIVERED", "OUT_FOR_DELIVERY"),
        ("DELIVERED", "CANCELLED"),
        ("CANCELLED", "PLACED"),
        ("CANCELLED", "ACCEPTED"),
    ]:
        assert is_legal_transition(cur, nxt) is False

    assert next_lifecycle_stage("PLACED") == "ACCEPTED"
    assert next_lifecycle_stage("ACCEPTED") == "PREPARING"
    assert next_lifecycle_stage("PREPARING") == "OUT_FOR_DELIVERY"
    assert next_lifecycle_stage("OUT_FOR_DELIVERY") == "DELIVERED"
    assert next_lifecycle_stage("DELIVERED") is None
    assert next_lifecycle_stage("CANCELLED") is None

    # Remaining ETA math
    assert (
        compute_remaining_eta_minutes(
            eta_minutes=30, status="PLACED", placed_at=START_IST, now=START_IST
        )
        == 30
    )
    assert (
        compute_remaining_eta_minutes(
            eta_minutes=30,
            status="PREPARING",
            placed_at=START_IST,
            now=START_IST + timedelta(minutes=12, seconds=30),
        )
        == 18
    )
    assert (
        compute_remaining_eta_minutes(
            eta_minutes=30,
            status="OUT_FOR_DELIVERY",
            placed_at=START_IST,
            now=START_IST + timedelta(minutes=45),
        )
        == 1
    )
    assert (
        compute_remaining_eta_minutes(
            eta_minutes=30,
            status="DELIVERED",
            placed_at=START_IST,
            now=START_IST + timedelta(minutes=45),
        )
        == 0
    )
    assert (
        compute_remaining_eta_minutes(
            eta_minutes=30,
            status="CANCELLED",
            placed_at=START_IST,
            now=START_IST + timedelta(minutes=2),
        )
        == 0
    )


def test_five_states_illegal_transitions_and_production_gate(
    lifecycle_env: tuple[TestClient, Session, list[datetime], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session, clock_box, _db_url = lifecycle_env
    headers, order_id = _place_one_order(client, session)

    # Skipping directly from PLACED -> DELIVERED is refused
    skip = client.post(
        f"/orders/{order_id}/advance", json={"target_status": "DELIVERED"}, headers=headers
    )
    assert skip.status_code == 409
    assert skip.json()["code"] == "ILLEGAL_TRANSITION"

    # Step through all 5 legal states via dev fast-forward
    seen = ["PLACED"]
    body: dict[str, Any] = {}
    for expected_stage in ORDER_LIFECYCLE_STAGES[1:]:
        adv = client.post(f"/orders/{order_id}/advance", json={}, headers=headers)
        assert adv.status_code == 200
        body = adv.json()
        assert body["status"] == expected_stage
        seen.append(expected_stage)
        assert [e["status"] for e in body["events"]] == seen
        if expected_stage == "PREPARING":
            # Late cancel refused in PREPARING
            late = client.post(f"/orders/{order_id}/cancel", json={}, headers=headers)
            assert late.status_code == 409
            assert late.json()["code"] == "CANNOT_CANCEL"
            # Backward transition refused
            back = client.post(
                f"/orders/{order_id}/advance", json={"target_status": "ACCEPTED"}, headers=headers
            )
            assert back.status_code == 409
            assert back.json()["code"] == "ILLEGAL_TRANSITION"

    assert body["remaining_eta_minutes"] == 0
    # Terminal state rejects both advance and cancel
    assert client.post(f"/orders/{order_id}/advance", json={}, headers=headers).status_code == 409
    assert client.post(f"/orders/{order_id}/cancel", json={}, headers=headers).status_code == 409

    # Dev fast-forward is disabled when APP_ENV=production
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    clock_box[0] = START_IST
    blocked = client.post(f"/orders/{order_id}/advance", json={}, headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "FORBIDDEN"


def test_idempotent_cancel_and_state_survives_restart(
    lifecycle_env: tuple[TestClient, Session, list[datetime], str],
) -> None:
    client, session, clock_box, db_url = lifecycle_env

    # Order 1: cancel twice in ACCEPTED is idempotent (no duplicate CANCELLED event)
    headers1, oid1 = _place_one_order(client, session)
    clock_box[0] = START_IST + timedelta(seconds=20)
    c1 = client.post(f"/orders/{oid1}/cancel", json={"reason": "Changed mind"}, headers=headers1)
    assert c1.status_code == 200
    assert c1.json()["status"] == "CANCELLED"
    assert c1.json()["remaining_eta_minutes"] == 0
    first_cancelled_at = c1.json()["cancelled_at"]
    event_count = len(c1.json()["events"])

    clock_box[0] = START_IST + timedelta(seconds=60)
    c2 = client.post(f"/orders/{oid1}/cancel", json={"reason": "Retry"}, headers=headers1)
    assert c2.status_code == 200
    assert c2.json()["status"] == "CANCELLED"
    assert c2.json()["cancelled_at"] == first_cancelled_at
    assert len(c2.json()["events"]) == event_count

    # Order 2: advance to PREPARING via dev fast-forward, simulate full restart, verify state persists
    clock_box[0] = START_IST
    headers2, oid2 = _place_one_order(client, session)
    assert client.post(f"/orders/{oid2}/advance", json={}, headers=headers2).status_code == 200
    prep = client.post(f"/orders/{oid2}/advance", json={}, headers=headers2)
    assert prep.status_code == 200
    assert prep.json()["status"] == "PREPARING"

    # Full restart: dispose engine, spin up fresh app & DB session on same SQLite file
    fresh_engine = make_engine(db_url)
    fresh_factory = sessionmaker(bind=fresh_engine, expire_on_commit=False)
    fresh_app = create_app()

    def _fresh_db() -> Generator[Session, None, None]:
        with fresh_factory() as s:
            yield s

    fresh_app.dependency_overrides[get_db] = _fresh_db
    # Even at t=0s (earlier than 45s offset), persisted PREPARING state must NEVER regress
    fresh_app.dependency_overrides[get_clock] = lambda: lambda: START_IST
    try:
        with TestClient(fresh_app) as restarted:
            after = restarted.get(f"/orders/{oid2}", headers=headers2)
            assert after.status_code == 200
            body = after.json()
            assert body["status"] == "PREPARING"
            assert [e["status"] for e in body["events"]] == ["PLACED", "ACCEPTED", "PREPARING"]
            assert body["remaining_eta_minutes"] == body["eta_minutes"]
    finally:
        fresh_engine.dispose()


def test_mcp_track_order_history_eta_and_idempotent_cancel(
    live_mcp_lifecycle: tuple[str, str, list[datetime], str],
) -> None:
    base_url, tok, clock_box, dish_id = live_mcp_lifecycle

    async def _run() -> None:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as client:
            # Order 1: advance through all 5 states via simulated clock
            clock_box[0] = START_IST
            assert not (await client.call_tool("add_to_cart", {"dish_id": dish_id})).is_error
            prev = await client.call_tool("preview_order", {})
            assert prev.structured_content is not None
            order = await client.call_tool(
                "place_order", {"confirmation_id": prev.structured_content["confirmation_id"]}
            )
            assert order.structured_content is not None
            oid = order.structured_content["order_id"]
            full_eta = order.structured_content["eta_minutes"]
            assert order.structured_content["remaining_eta_minutes"] == full_eta

            # Advance 200s -> DELIVERED with all 5 events and remaining_eta_minutes == 0
            clock_box[0] = START_IST + timedelta(seconds=200)
            tracked = await client.call_tool("track_order", {"order_id": oid})
            assert not tracked.is_error
            t_data = tracked.structured_content
            assert t_data is not None
            assert t_data["status"] == "DELIVERED"
            assert t_data["remaining_eta_minutes"] == 0
            assert [e["status"] for e in t_data["events"]] == list(ORDER_LIFECYCLE_STAGES)

            # Late cancel refused
            late = await client.call_tool("cancel_order", {"order_id": oid}, raise_on_error=False)
            assert late.is_error
            assert json.loads(late.content[0].text)["code"] == "CANNOT_CANCEL"  # type: ignore[union-attr]

            # Order 2: cancel twice is idempotent
            clock_box[0] = START_IST
            assert not (await client.call_tool("add_to_cart", {"dish_id": dish_id})).is_error
            prev2 = await client.call_tool("preview_order", {})
            assert prev2.structured_content is not None
            order2 = await client.call_tool(
                "place_order", {"confirmation_id": prev2.structured_content["confirmation_id"]}
            )
            assert order2.structured_content is not None
            oid2 = order2.structured_content["order_id"]

            c1 = await client.call_tool("cancel_order", {"order_id": oid2, "reason": "Oops"})
            assert not c1.is_error and c1.structured_content is not None
            c2 = await client.call_tool("cancel_order", {"order_id": oid2, "reason": "Again"})
            assert not c2.is_error and c2.structured_content is not None
            assert c1.structured_content["status"] == "CANCELLED"
            assert c2.structured_content["status"] == "CANCELLED"
            assert c2.structured_content["cancelled_at"] == c1.structured_content["cancelled_at"]
            assert len(c2.structured_content["events"]) == len(c1.structured_content["events"])

    asyncio.run(_run())
