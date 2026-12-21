"""P11 tests: injectable IST clock, overnight hours, boundary minutes, and closing mid-checkout."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.commerce import is_restaurant_open_now
from backend.app.db.models import Dish, Order, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")


def _ist(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=IST).astimezone(UTC)


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p11.db').as_posix()}"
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
def clock_env(
    tmp_path: Path,
) -> Generator[tuple[TestClient, Session, list[datetime]], None, None]:
    db_url = _seed_db(tmp_path)
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    clock_box = [_ist(2026, 12, 21, 19, 0)]  # both daytime & overnight open

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    client = TestClient(app)
    try:
        yield client, session, clock_box
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_mcp_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str, list[datetime], sessionmaker[Session]], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    factory = get_session_factory()
    with factory() as session:
        tok = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=1000),
        )

    clock_box = [_ist(2026, 12, 21, 19, 0)]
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
        yield base_url, tok, clock_box, factory
    finally:
        reset_mcp_clock()
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("is_open_flag", "open_hours", "now", "expected_open"),
    [
        # Daytime 10:00-23:00 IST boundary minutes
        pytest.param(True, "10:00-23:00", _ist(2026, 12, 21, 9, 59, 59), False, id="day_09_59_59"),
        pytest.param(True, "10:00-23:00", _ist(2026, 12, 21, 10, 0, 0), True, id="day_10_00_00"),
        pytest.param(True, "10:00-23:00", _ist(2026, 12, 21, 22, 59, 59), True, id="day_22_59_59"),
        pytest.param(True, "10:00-23:00", _ist(2026, 12, 21, 23, 0, 0), False, id="day_23_00_00"),
        # Naive UTC equivalents for 10:00 IST (04:30Z) and 23:00 IST (17:30Z)
        pytest.param(
            True, "10:00-23:00", datetime(2026, 12, 21, 4, 29, 0), False, id="naive_04_29z"
        ),
        pytest.param(
            True, "10:00-23:00", datetime(2026, 12, 21, 4, 30, 0), True, id="naive_04_30z"
        ),
        pytest.param(
            True, "10:00-23:00", datetime(2026, 12, 21, 17, 29, 0), True, id="naive_17_29z"
        ),
        pytest.param(
            True, "10:00-23:00", datetime(2026, 12, 21, 17, 30, 0), False, id="naive_17_30z"
        ),
        # Overnight 18:00-02:00 IST boundary minutes
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 21, 17, 59, 59), False, id="ovn_17_59_59"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 21, 18, 0, 0), True, id="ovn_18_00_00"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 21, 23, 59, 59), True, id="ovn_23_59_59"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 22, 0, 0, 0), True, id="ovn_00_00_00"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 22, 1, 59, 59), True, id="ovn_01_59_59"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 22, 2, 0, 0), False, id="ovn_02_00_00"),
        pytest.param(True, "18:00-02:00", _ist(2026, 12, 22, 3, 0, 0), False, id="ovn_03_00_00"),
        # Explicit flag overrides open_hours; 24h window; invalid format fails closed
        pytest.param(False, "10:00-23:00", _ist(2026, 12, 21, 14, 0), False, id="flag_closed"),
        pytest.param(True, "00:00-00:00", _ist(2026, 12, 21, 3, 0), True, id="24h_open"),
        pytest.param(True, "bad-hours", _ist(2026, 12, 21, 14, 0), False, id="invalid_hours"),
    ],
)
def test_boundary_minutes_ist_and_overnight(
    is_open_flag: bool,
    open_hours: str,
    now: datetime,
    expected_open: bool,
) -> None:
    is_open, reason = is_restaurant_open_now(
        is_open_flag=is_open_flag,
        open_hours=open_hours,
        now=now,
        timezone_name="Asia/Kolkata",
    )
    assert is_open is expected_open
    assert reason


def test_search_flags_and_hides_closed_by_clock(
    clock_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, clock_box = clock_env
    day_count = session.scalar(
        select(func.count(Restaurant.id)).where(
            Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00"
        )
    )
    ovn_count = session.scalar(
        select(func.count(Restaurant.id)).where(
            Restaurant.is_open.is_(True), Restaurant.open_hours == "18:00-02:00"
        )
    )
    assert day_count and ovn_count

    # 19:00 IST: both daytime and overnight open
    clock_box[0] = _ist(2026, 12, 21, 19, 0)
    assert client.get("/restaurants", params={"open_only": "true", "limit": 200}).json()[
        "total"
    ] == (day_count + ovn_count)

    # 14:00 IST: daytime open, overnight hidden when open_only=true, flagged when false
    clock_box[0] = _ist(2026, 12, 21, 14, 0)
    assert (
        client.get("/restaurants", params={"open_only": "true", "limit": 200}).json()["total"]
        == day_count
    )
    all_14 = client.get("/restaurants", params={"open_only": "false", "limit": 200}).json()
    assert all_14["total"] == 120
    ovn_flagged = [r for r in all_14["items"] if r["open_hours"] == "18:00-02:00" and r["is_open"]]
    assert len(ovn_flagged) == ovn_count
    assert all(r["is_open_now"] is False for r in ovn_flagged)
    assert all("18:00-02:00" in r["open_status_reason"] for r in ovn_flagged)

    # 01:00 IST: only overnight open
    clock_box[0] = _ist(2026, 12, 22, 1, 0)
    assert (
        client.get("/restaurants", params={"open_only": "true", "limit": 200}).json()["total"]
        == ovn_count
    )

    # 03:00 IST: zero restaurants open
    clock_box[0] = _ist(2026, 12, 22, 3, 0)
    assert (
        client.get("/restaurants", params={"open_only": "true", "limit": 200}).json()["total"] == 0
    )


def test_menu_cart_preview_and_closing_between_preview_and_place(
    clock_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, clock_box = clock_env
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    day_rest = session.scalar(
        select(Restaurant).where(
            Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00"
        )
    )
    ovn_rest = session.scalar(
        select(Restaurant).where(
            Restaurant.is_open.is_(True), Restaurant.open_hours == "18:00-02:00"
        )
    )
    assert day_rest is not None and ovn_rest is not None
    day_dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == day_rest.id, Dish.veg_type == "veg")
    )
    ovn_dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == ovn_rest.id, Dish.veg_type == "veg")
    )
    assert day_dish is not None and ovn_dish is not None

    # Menu reflects clock
    clock_box[0] = _ist(2026, 12, 21, 9, 59)
    assert client.get(f"/restaurants/{day_rest.id}/menu").json()["is_open_now"] is False
    # Add blocked at 09:59 IST
    blocked_add = client.post(
        "/cart/items", json={"dish_id": day_dish.id, "quantity": 1}, headers=headers
    )
    assert blocked_add.status_code == 409
    assert blocked_add.json()["code"] == "CLOSED"

    # At 22:59 IST: add + preview succeed
    clock_box[0] = _ist(2026, 12, 21, 22, 59)
    assert client.get(f"/restaurants/{day_rest.id}/menu").json()["is_open_now"] is True
    assert (
        client.post(
            "/cart/items", json={"dish_id": day_dish.id, "quantity": 1}, headers=headers
        ).status_code
        == 200
    )
    prev = client.post("/orders/preview", json={}, headers=headers)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Restaurant closes at 23:00 IST between preview and place!
    clock_box[0] = _ist(2026, 12, 21, 23, 0)
    assert client.get(f"/restaurants/{day_rest.id}/menu").json()["is_open_now"] is False
    # Increasing quantity after closing is also blocked; removing (quantity=0) still works!
    patch_up = client.patch(f"/cart/items/{day_dish.id}", json={"quantity": 2}, headers=headers)
    assert patch_up.status_code == 409
    assert patch_up.json()["code"] == "CLOSED"

    place_blocked = client.post("/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert place_blocked.status_code == 409
    assert place_blocked.json()["code"] == "CLOSED"
    assert session.scalar(select(func.count(Order.id))) == 0

    # Clear cart and test overnight restaurant closing between 01:59 and 02:00 IST
    assert (
        client.patch(
            f"/cart/items/{day_dish.id}", json={"quantity": 0}, headers=headers
        ).status_code
        == 200
    )
    clock_box[0] = _ist(2026, 12, 22, 1, 59)
    assert (
        client.post(
            "/cart/items", json={"dish_id": ovn_dish.id, "quantity": 1}, headers=headers
        ).status_code
        == 200
    )
    ovn_prev = client.post("/orders/preview", json={}, headers=headers)
    assert ovn_prev.status_code == 200
    ovn_conf = ovn_prev.json()["confirmation_id"]

    clock_box[0] = _ist(2026, 12, 22, 2, 0)
    ovn_place = client.post("/orders", json={"confirmation_id": ovn_conf}, headers=headers)
    assert ovn_place.status_code == 409
    assert ovn_place.json()["code"] == "CLOSED"
    assert session.scalar(select(func.count(Order.id))) == 0


def test_mcp_enforces_clock_across_search_add_preview_place(
    live_mcp_clock: tuple[str, str, list[datetime], sessionmaker[Session]],
) -> None:
    base_url, tok, clock_box, factory = live_mcp_clock
    with factory() as session:
        day_rest = session.scalar(
            select(Restaurant).where(
                Restaurant.city == "Hyderabad",
                Restaurant.is_open.is_(True),
                Restaurant.open_hours == "10:00-23:00",
            )
        )
        assert day_rest is not None
        day_dish = session.scalar(
            select(Dish).where(Dish.restaurant_id == day_rest.id, Dish.veg_type == "veg")
        )
        assert day_dish is not None
        day_rest_id = day_rest.id
        day_dish_id = day_dish.id

    async def _run() -> None:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as client:
            # At 03:00 IST: no restaurants open in search
            clock_box[0] = _ist(2026, 12, 22, 3, 0)
            s_closed = await client.call_tool("search_restaurants", {"limit": 8})
            assert not s_closed.is_error
            assert s_closed.structured_content is not None
            assert s_closed.structured_content["total"] == 0

            # At 23:00 IST: add_to_cart blocked with CLOSED
            clock_box[0] = _ist(2026, 12, 21, 23, 0)
            add_err = await client.call_tool(
                "add_to_cart", {"dish_id": day_dish_id, "quantity": 1}, raise_on_error=False
            )
            assert add_err.is_error
            payload = json.loads(add_err.content[0].text)  # type: ignore[union-attr]
            assert payload["code"] == "CLOSED"

            # At 22:59 IST: add + preview succeed
            clock_box[0] = _ist(2026, 12, 21, 22, 59)
            m_open = await client.call_tool("get_menu", {"restaurant_id": day_rest_id})
            assert not m_open.is_error
            assert m_open.structured_content is not None
            assert m_open.structured_content["is_open_now"] is True
            add_ok = await client.call_tool("add_to_cart", {"dish_id": day_dish_id, "quantity": 1})
            assert not add_ok.is_error
            prev = await client.call_tool("preview_order", {})
            assert not prev.is_error
            assert prev.structured_content is not None
            conf_id = prev.structured_content["confirmation_id"]

            # Advance clock to 23:00 IST -> place_order blocked with CLOSED
            clock_box[0] = _ist(2026, 12, 21, 23, 0)
            place_err = await client.call_tool(
                "place_order", {"confirmation_id": conf_id}, raise_on_error=False
            )
            assert place_err.is_error
            err_payload = json.loads(place_err.content[0].text)  # type: ignore[union-attr]
            assert err_payload["code"] == "CLOSED"

    asyncio.run(_run())
    with factory() as session:
        assert session.scalar(select(func.count(Order.id))) == 0
