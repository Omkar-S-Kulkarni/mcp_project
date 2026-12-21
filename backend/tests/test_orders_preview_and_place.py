"""Tests for commerce helpers, preview/place confirmation flow, price snapshots, and races."""

from __future__ import annotations

import threading
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.main import create_app
from backend.app.api.orders import get_clock
from backend.app.core.commerce import (
    compute_cart_hash,
    compute_eta_minutes,
    haversine_km,
    is_restaurant_open_now,
)
from backend.app.core.errors import AppError
from backend.app.db.models import Dish, Order, OrderItem, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, make_engine
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token, resolve_user_from_token
from backend.app.services.cart import add_to_cart
from backend.app.services.orders import place_order, preview_order

IST = ZoneInfo("Asia/Kolkata")
OPEN_DAYTIME = datetime(2026, 12, 21, 14, 0, tzinfo=IST).astimezone(UTC)


def _setup_db(tmp_path: Path) -> tuple[str, sessionmaker[Session]]:
    db_url = f"sqlite:///{(tmp_path / 'orders.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    return db_url, factory


@pytest.fixture()
def order_env(
    tmp_path: Path,
) -> Generator[tuple[TestClient, Session, list[datetime]], None, None]:
    _, factory = _setup_db(tmp_path)
    session = factory()
    clock_box = [OPEN_DAYTIME]

    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    client = TestClient(app)
    try:
        yield client, session, clock_box
    finally:
        session.close()
        factory.kw["bind"].dispose()  # type: ignore[union-attr]


def _token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> dict[str, str]:
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_commerce_helpers_eta_clock_and_hash() -> None:
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == pytest.approx(0.0)
    assert compute_eta_minutes(20, (12.9716, 77.5946), (12.9716, 77.5946), minutes_per_km=4.0) == 20
    assert compute_eta_minutes(15, (12.9716, 77.5946), None) == 25

    # Standard daytime hours 10:00-23:00 IST
    assert is_restaurant_open_now(
        is_open_flag=True,
        open_hours="10:00-23:00",
        now=datetime(2026, 12, 21, 14, 0, tzinfo=IST),
    )[0]
    assert not is_restaurant_open_now(
        is_open_flag=True,
        open_hours="10:00-23:00",
        now=datetime(2026, 12, 21, 23, 30, tzinfo=IST),
    )[0]
    # Explicit is_open=False always overrides open_hours.
    assert not is_restaurant_open_now(
        is_open_flag=False,
        open_hours="10:00-23:00",
        now=datetime(2026, 12, 21, 14, 0, tzinfo=IST),
    )[0]
    # Overnight hours 18:00-02:00 IST
    assert is_restaurant_open_now(
        is_open_flag=True,
        open_hours="18:00-02:00",
        now=datetime(2026, 12, 21, 23, 30, tzinfo=IST),
    )[0]
    assert is_restaurant_open_now(
        is_open_flag=True,
        open_hours="18:00-02:00",
        now=datetime(2026, 12, 22, 1, 30, tzinfo=IST),
    )[0]
    assert not is_restaurant_open_now(
        is_open_flag=True,
        open_hours="18:00-02:00",
        now=datetime(2026, 12, 21, 14, 0, tzinfo=IST),
    )[0]

    base = compute_cart_hash(
        user_id="u1",
        restaurant_id="R001",
        items=[("D0001", 1, 34300), ("D0005", 2, 28600)],
        delivery_address="MG Road",
    )
    reordered = compute_cart_hash(
        user_id="u1",
        restaurant_id="R001",
        items=[("D0005", 2, 28600), ("D0001", 1, 34300)],
        delivery_address="  mg   road ",
    )
    assert base == reordered
    assert base != compute_cart_hash(
        user_id="u1",
        restaurant_id="R001",
        items=[("D0001", 2, 34300), ("D0005", 2, 28600)],
        delivery_address="MG Road",
    )
    assert base != compute_cart_hash(
        user_id="u1",
        restaurant_id="R001",
        items=[("D0001", 1, 34300), ("D0005", 2, 28600)],
        delivery_address="Indiranagar",
    )


def test_full_flow_and_price_snapshot(
    order_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, _ = order_env
    headers = _token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=400)

    # token -> search -> menu -> cart -> preview -> place -> status
    search = client.get("/restaurants", params={"city": "Bengaluru", "q": "Chaat Hub"})
    assert search.status_code == 200
    rid = search.json()["items"][0]["id"]
    assert rid == "R001"

    menu = client.get(f"/restaurants/{rid}/menu", headers=headers)
    assert menu.status_code == 200
    dish = menu.json()["items"][0]

    add = client.post("/cart/items", json={"dish_id": dish["id"], "quantity": 1}, headers=headers)
    assert add.status_code == 200

    preview = client.post("/orders/preview", json={}, headers=headers)
    assert preview.status_code == 200
    pbody = preview.json()
    assert pbody["confirmation_id"]
    assert pbody["subtotal_paise"] == dish["price_paise"]
    assert pbody["total_paise"] == dish["price_paise"]
    assert pbody["eta_minutes"] >= dish["prep_minutes"]
    assert pbody["safety_receipt"]["all_passed"] is True
    assert pbody["requires_high_value_confirm"] is False

    placed = client.post(
        "/orders",
        json={"confirmation_id": pbody["confirmation_id"]},
        headers=headers,
    )
    assert placed.status_code == 201
    obody = placed.json()
    assert obody["status"] == "PLACED"
    assert obody["items"][0]["unit_price_paise"] == dish["price_paise"]
    assert obody["events"][0]["status"] == "PLACED"

    # Cart is cleared after placing.
    assert client.get("/cart", headers=headers).json()["item_count"] == 0

    # Changing dish price later does NOT alter the historical order_items price snapshot.
    dish_row = session.get(Dish, dish["id"])
    assert dish_row is not None
    dish_row.price_paise = dish["price_paise"] + 9900
    session.commit()

    status_resp = client.get(f"/orders/{obody['order_id']}", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["items"][0]["unit_price_paise"] == dish["price_paise"]

    # Another user cannot read this order.
    other_headers = _token(client, diet="veg", city="Bengaluru")
    assert client.get(f"/orders/{obody['order_id']}", headers=other_headers).status_code == 404


def test_fake_reused_expired_wrong_user_and_stale_confirmations_fail(
    order_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, clock_box = order_env
    headers = _token(client, diet="veg", city="Bengaluru", budget=1000)
    other_headers = _token(client, diet="veg", city="Bengaluru", budget=1000)

    # Missing & fake confirmation ids fail.
    assert client.post("/orders", json={}, headers=headers).json()["code"] == "CONFIRMATION_MISSING"
    assert (
        client.post("/orders", json={"confirmation_id": "fake-id"}, headers=headers).json()["code"]
        == "CONFIRMATION_INVALID"
    )

    # Add safe dish D0001 and preview.
    assert (
        client.post(
            "/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers
        ).status_code
        == 200
    )
    conf_id = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]

    # Another user cannot use this confirmation id.
    wrong_user = client.post("/orders", json={"confirmation_id": conf_id}, headers=other_headers)
    assert wrong_user.status_code == 403
    assert wrong_user.json()["code"] == "CONFIRMATION_INVALID"

    # Mutate cart quantity -> stale cart fails CART_CHANGED.
    client.patch("/cart/items/D0001", json={"quantity": 2}, headers=headers)
    stale = client.post("/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert stale.status_code == 409
    assert stale.json()["code"] == "CART_CHANGED"

    # Refresh preview, then mutate dish price in DB -> CART_CHANGED.
    conf_price = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    d0001 = session.get(Dish, "D0001")
    assert d0001 is not None
    orig_price = d0001.price_paise
    d0001.price_paise = orig_price + 5000
    session.commit()
    stale_price = client.post("/orders", json={"confirmation_id": conf_price}, headers=headers)
    assert stale_price.status_code == 409
    assert stale_price.json()["code"] == "CART_CHANGED"
    d0001.price_paise = orig_price
    session.commit()

    # Address mismatch -> CART_CHANGED.
    conf_addr = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    stale_addr = client.post(
        "/orders",
        json={"confirmation_id": conf_addr, "delivery_address": "999 Other Street"},
        headers=headers,
    )
    assert stale_addr.status_code == 409
    assert stale_addr.json()["code"] == "CART_CHANGED"

    # Expired confirmation id -> CONFIRMATION_EXPIRED.
    conf_exp = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    clock_box[0] = OPEN_DAYTIME + timedelta(minutes=6)
    expired = client.post("/orders", json={"confirmation_id": conf_exp}, headers=headers)
    assert expired.status_code == 409
    assert expired.json()["code"] == "CONFIRMATION_EXPIRED"
    clock_box[0] = OPEN_DAYTIME

    # Place valid order, then reuse confirmation id -> CONFIRMATION_USED.
    conf_ok = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    ok = client.post("/orders", json={"confirmation_id": conf_ok}, headers=headers)
    assert ok.status_code == 201
    reused = client.post("/orders", json={"confirmation_id": conf_ok}, headers=headers)
    assert reused.status_code == 409
    assert reused.json()["code"] == "CONFIRMATION_USED"


def test_restaurant_closed_and_safety_change_after_preview_block_place(
    order_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, session, _ = order_env
    headers = _token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    client.post("/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=headers)

    conf_id = client.post("/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    r001 = session.get(Restaurant, "R001")
    assert r001 is not None
    r001.is_open = False
    session.commit()

    closed = client.post("/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert closed.status_code == 409
    assert closed.json()["code"] == "CLOSED"

    r001.is_open = True
    d0001 = session.get(Dish, "D0001")
    assert d0001 is not None
    d0001.allergens = ["peanut"]
    session.commit()

    unsafe = client.post("/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert unsafe.status_code == 400
    assert unsafe.json()["code"] == "ALLERGEN_BLOCKED"


def test_high_value_order_requires_second_confirm_and_budget_warning(
    order_env: tuple[TestClient, Session, list[datetime]],
) -> None:
    client, _, _ = order_env
    headers = _token(client, diet="veg", city="Bengaluru", budget=500)

    # D0001 is ₹343 -> qty 7 = ₹2,401 (> ₹2,000 threshold and > ₹500 budget).
    add = client.post("/cart/items", json={"dish_id": "D0001", "quantity": 7}, headers=headers)
    assert add.status_code == 200

    preview = client.post("/orders/preview", json={}, headers=headers)
    assert preview.status_code == 200
    pbody = preview.json()
    assert pbody["requires_high_value_confirm"] is True
    assert pbody["exceeds_default_budget"] is True
    assert len(pbody["warnings"]) == 2

    # First place attempt without confirm_high_value fails cleanly and keeps confirmation usable.
    blocked = client.post(
        "/orders", json={"confirmation_id": pbody["confirmation_id"]}, headers=headers
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "HIGH_VALUE_CONFIRM_REQUIRED"

    confirmed = client.post(
        "/orders",
        json={"confirmation_id": pbody["confirmation_id"], "confirm_high_value": True},
        headers=headers,
    )
    assert confirmed.status_code == 201
    assert confirmed.json()["high_value_confirmed"] is True


def test_concurrent_double_place_creates_only_one_order(tmp_path: Path) -> None:
    _, factory = _setup_db(tmp_path)
    try:
        with factory() as setup_session:
            raw_tok = create_eval_user_and_token(
                setup_session,
                EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=1000),
            )
            user = resolve_user_from_token(setup_session, raw_tok)
            assert user is not None
            add_to_cart(setup_session, user, dish_id="D0001", quantity=1, now=OPEN_DAYTIME)
            preview = preview_order(setup_session, user, now=OPEN_DAYTIME)
            conf_id = preview.confirmation_id

        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        lock = threading.Lock()

        def worker() -> None:
            with factory() as s:
                u = resolve_user_from_token(s, raw_tok)
                assert u is not None
                barrier.wait()
                try:
                    place_order(s, u, confirmation_id=conf_id, now=OPEN_DAYTIME)
                    outcome = "placed"
                except AppError as exc:
                    outcome = exc.code
                except Exception:
                    outcome = "conflict"
                with lock:
                    outcomes.append(outcome)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert outcomes.count("placed") == 1
        assert len(outcomes) == 2

        with factory() as check_session:
            assert check_session.scalar(select(Order)) is not None
            assert check_session.query(Order).count() == 1
            assert check_session.query(OrderItem).count() == 1
    finally:
        factory.kw["bind"].dispose()  # type: ignore[union-attr]
