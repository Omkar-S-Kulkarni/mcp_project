"""P16 tests: confirmation expiry, single use, cart hash, 20-thread concurrency, safe retry, high-value."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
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
from backend.app.db.models import Dish, Order, OrderItem, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token

IST = ZoneInfo("Asia/Kolkata")
OPEN_IST = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _seed_db(tmp_path: Path, name: str = "p16.db") -> str:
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


@pytest.fixture()
def conf_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Session, list[datetime]], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT", "100")
    monkeypatch.setenv("CONFIRMATION_TTL_SECONDS", "300")
    monkeypatch.setenv("DELIVERY_FEE_PAISE", "0")
    get_settings.cache_clear()

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    clock_box = [OPEN_IST]

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]
    try:
        with TestClient(app) as client:
            yield client, session, clock_box
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()
        get_settings.cache_clear()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_http_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, sessionmaker[Session]], None, None]:
    db_url = _seed_db(tmp_path, "p16_live.db")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT", "100")
    monkeypatch.setenv("CONFIRMATION_TTL_SECONDS", "300")
    get_settings.cache_clear()
    get_engine.cache_clear()

    set_mcp_clock(lambda: OPEN_IST)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: OPEN_IST

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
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

    factory = get_session_factory()
    try:
        yield base_url, factory
    finally:
        reset_mcp_clock()
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_every_confirmation_rejection_reason_and_safe_retry(
    conf_env: tuple[TestClient, Session, list[datetime]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session, clock_box = conf_env

    def _tok(**kwargs: object) -> dict[str, str]:
        payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000, **kwargs}
        return {
            "Authorization": f"Bearer {client.post('/api/eval/token', json=payload).json()['token']}"
        }

    hdr_a = _tok()
    hdr_b = _tok()

    # Pick two open Bengaluru restaurants with veg dishes
    open_rests = list(
        session.scalars(
            select(Restaurant)
            .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
            .order_by(Restaurant.id.asc())
        ).all()
    )
    rest1, rest2 = open_rests[0], open_rests[1]
    dish1 = session.scalar(
        select(Dish).where(Dish.restaurant_id == rest1.id, Dish.veg_type == "veg")
    )
    dish2 = session.scalar(
        select(Dish).where(Dish.restaurant_id == rest2.id, Dish.veg_type == "veg")
    )
    assert dish1 is not None and dish2 is not None

    # 1. Missing / whitespace confirmation_id -> 400 CONFIRMATION_MISSING
    for bad_body in ({}, {"confirmation_id": "   "}):
        r = client.post("/orders", json=bad_body, headers=hdr_a)
        assert r.status_code == 400 and r.json()["code"] == "CONFIRMATION_MISSING"

    # 2. Unknown confirmation_id -> 400 CONFIRMATION_INVALID
    r_fake = client.post("/orders", json={"confirmation_id": "nonexistent"}, headers=hdr_a)
    assert r_fake.status_code == 400 and r_fake.json()["code"] == "CONFIRMATION_INVALID"

    # Build cart for A
    assert (
        client.post(
            "/cart/items", json={"dish_id": dish1.id, "quantity": 1}, headers=hdr_a
        ).status_code
        == 200
    )
    p1 = client.post("/orders/preview", json={}, headers=hdr_a).json()
    c1 = p1["confirmation_id"]

    # 3. Another user's confirmation_id -> 403 CONFIRMATION_INVALID
    r_other = client.post("/orders", json={"confirmation_id": c1}, headers=hdr_b)
    assert r_other.status_code == 403 and r_other.json()["code"] == "CONFIRMATION_INVALID"

    # 4. Exact expiry boundary (expires_at == current) -> 409 CONFIRMATION_EXPIRED
    clock_box[0] = OPEN_IST + timedelta(seconds=300)
    r_exp = client.post("/orders", json={"confirmation_id": c1}, headers=hdr_a)
    assert r_exp.status_code == 409 and r_exp.json()["code"] == "CONFIRMATION_EXPIRED"
    clock_box[0] = OPEN_IST

    # 5. Cart cleared after preview -> 400 CART_EMPTY
    c_empty = client.post("/orders/preview", json={}, headers=hdr_a).json()["confirmation_id"]
    client.delete("/cart", headers=hdr_a)
    r_empty = client.post("/orders", json={"confirmation_id": c_empty}, headers=hdr_a)
    assert r_empty.status_code == 400 and r_empty.json()["code"] == "CART_EMPTY"

    # 6. Cart swapped to another restaurant -> 409 CART_CHANGED
    client.post("/cart/items", json={"dish_id": dish1.id, "quantity": 1}, headers=hdr_a)
    c_swap = client.post("/orders/preview", json={}, headers=hdr_a).json()["confirmation_id"]
    client.delete("/cart", headers=hdr_a)
    client.post("/cart/items", json={"dish_id": dish2.id, "quantity": 1}, headers=hdr_a)
    r_swap = client.post("/orders", json={"confirmation_id": c_swap}, headers=hdr_a)
    assert r_swap.status_code == 409 and r_swap.json()["code"] == "CART_CHANGED"

    # 7. Delivery fee changed after preview -> 409 CART_CHANGED
    c_fee = client.post("/orders/preview", json={}, headers=hdr_a).json()["confirmation_id"]
    monkeypatch.setenv("DELIVERY_FEE_PAISE", "2500")
    get_settings.cache_clear()
    r_fee = client.post("/orders", json={"confirmation_id": c_fee}, headers=hdr_a)
    assert r_fee.status_code == 409 and r_fee.json()["code"] == "CART_CHANGED"
    monkeypatch.setenv("DELIVERY_FEE_PAISE", "0")
    get_settings.cache_clear()

    # 8. Address changed -> 409 CART_CHANGED; dish price changed -> 409 CART_CHANGED
    c_addr = client.post(
        "/orders/preview", json={"delivery_address": "Home A"}, headers=hdr_a
    ).json()["confirmation_id"]
    r_addr = client.post(
        "/orders",
        json={"confirmation_id": c_addr, "delivery_address": "Office B"},
        headers=hdr_a,
    )
    assert r_addr.status_code == 409 and r_addr.json()["code"] == "CART_CHANGED"

    orig_price = dish2.price_paise
    dish2.price_paise = orig_price + 1000
    session.commit()
    r_price = client.post(
        "/orders",
        json={"confirmation_id": c_addr, "delivery_address": "Home A"},
        headers=hdr_a,
    )
    assert r_price.status_code == 409 and r_price.json()["code"] == "CART_CHANGED"
    dish2.price_paise = orig_price
    session.commit()

    # 9. Restaurant closed between preview and place -> 409 CLOSED
    rest2.is_open = False
    session.commit()
    r_closed = client.post(
        "/orders",
        json={"confirmation_id": c_addr, "delivery_address": "Home A"},
        headers=hdr_a,
    )
    assert r_closed.status_code == 409 and r_closed.json()["code"] == "CLOSED"
    rest2.is_open = True
    session.commit()

    # 10. Safety violation introduced between preview and place -> 400 DIET_BLOCKED
    orig_veg = dish2.veg_type
    dish2.veg_type = "nonveg"
    session.commit()
    r_unsafe = client.post(
        "/orders",
        json={"confirmation_id": c_addr, "delivery_address": "Home A"},
        headers=hdr_a,
    )
    assert r_unsafe.status_code == 400 and r_unsafe.json()["code"] == "DIET_BLOCKED"
    dish2.veg_type = orig_veg
    session.commit()

    # 11. Idempotency-Key header mismatch with body -> 400 IDEMPOTENCY_KEY_MISMATCH
    r_mismatch = client.post(
        "/orders",
        json={
            "confirmation_id": c_addr,
            "delivery_address": "Home A",
            "idempotency_key": "k-body",
        },
        headers={**hdr_a, "Idempotency-Key": "k-header"},
    )
    assert r_mismatch.status_code == 400 and r_mismatch.json()["code"] == "IDEMPOTENCY_KEY_MISMATCH"

    # 12. High-value (> Rs 2,000) rejection preserves confirmation for second confirm + safe retry
    qty_hv = max(1, (205_000 // dish2.price_paise) + 1)
    client.patch(f"/cart/items/{dish2.id}", json={"quantity": qty_hv}, headers=hdr_a)
    hv_prev = client.post("/orders/preview", json={}, headers=hdr_a).json()
    assert hv_prev["requires_high_value_confirm"] is True
    c_hv = hv_prev["confirmation_id"]

    r_hv_block = client.post("/orders", json={"confirmation_id": c_hv}, headers=hdr_a)
    assert r_hv_block.status_code == 409
    assert r_hv_block.json()["code"] == "HIGH_VALUE_CONFIRM_REQUIRED"

    # Now place with confirm_high_value=True and idempotency_key="retry-hv"
    r_hv_ok = client.post(
        "/orders",
        json={"confirmation_id": c_hv, "confirm_high_value": True, "idempotency_key": "retry-hv"},
        headers=hdr_a,
    )
    assert r_hv_ok.status_code == 201
    order_id = r_hv_ok.json()["order_id"]

    # 13. Safe retry with SAME confirmation_id + idempotency_key returns the EXACT same order
    r_replay = client.post(
        "/orders",
        json={"confirmation_id": c_hv, "confirm_high_value": True},
        headers={**hdr_a, "Idempotency-Key": "retry-hv"},
    )
    assert r_replay.status_code == 200
    assert r_replay.headers.get("X-Idempotent-Replay") == "true"
    assert r_replay.json()["order_id"] == order_id
    assert r_replay.json()["total_paise"] == r_hv_ok.json()["total_paise"]

    # 14. Single-use enforcement: reusing confirmation_id WITHOUT key or WITH different key fails
    r_reuse_nokey = client.post(
        "/orders", json={"confirmation_id": c_hv, "confirm_high_value": True}, headers=hdr_a
    )
    assert r_reuse_nokey.status_code == 409 and r_reuse_nokey.json()["code"] == "CONFIRMATION_USED"

    r_reuse_diff = client.post(
        "/orders",
        json={"confirmation_id": c_hv, "confirm_high_value": True, "idempotency_key": "other-key"},
        headers=hdr_a,
    )
    assert r_reuse_diff.status_code == 409 and r_reuse_diff.json()["code"] == "CONFIRMATION_USED"

    # 15. Reusing old idempotency_key with a new confirmation_id -> 409 IDEMPOTENCY_CONFLICT
    client.post("/cart/items", json={"dish_id": dish2.id, "quantity": 1}, headers=hdr_a)
    c_new = client.post("/orders/preview", json={}, headers=hdr_a).json()["confirmation_id"]
    r_conflict = client.post(
        "/orders",
        json={"confirmation_id": c_new, "idempotency_key": "retry-hv"},
        headers=hdr_a,
    )
    assert r_conflict.status_code == 409 and r_conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    assert session.scalar(select(func.count(Order.id))) == 1


def test_twenty_concurrent_place_calls_single_use_and_safe_retry(
    live_http_server: tuple[str, sessionmaker[Session]],
) -> None:
    base_url, factory = live_http_server

    # Scenario A: 20 concurrent HTTP POST /orders calls WITHOUT idempotency_key -> 1 wins, 19 CONFIRMATION_USED
    with factory() as session:
        tok_a = create_eval_user_and_token(
            session, EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=1000)
        )
        tok_b = create_eval_user_and_token(
            session, EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=1000)
        )

    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    httpx.post(
        f"{base_url}/cart/items",
        json={"dish_id": "D0001", "quantity": 1},
        headers=hdr_a,
        timeout=5.0,
    ).raise_for_status()
    conf_a = httpx.post(f"{base_url}/orders/preview", json={}, headers=hdr_a, timeout=5.0).json()[
        "confirmation_id"
    ]

    barrier_a = threading.Barrier(20)
    results_a: list[tuple[int, str]] = []
    lock_a = threading.Lock()

    def worker_single_use() -> None:
        with httpx.Client(timeout=15.0) as client:
            barrier_a.wait()
            resp = client.post(
                f"{base_url}/orders", json={"confirmation_id": conf_a}, headers=hdr_a
            )
            code = (
                resp.json().get("order_id")
                if resp.status_code == 201
                else resp.json().get("code", "")
            )
            with lock_a:
                results_a.append((resp.status_code, str(code)))

    threads_a = [threading.Thread(target=worker_single_use) for _ in range(20)]
    for t in threads_a:
        t.start()
    for t in threads_a:
        t.join()

    assert len(results_a) == 20
    assert sum(1 for sc, _ in results_a if sc == 201) == 1, results_a
    assert sum(1 for sc, code in results_a if sc == 409 and code == "CONFIRMATION_USED") == 19, (
        results_a
    )

    # Scenario B: 20 concurrent HTTP POST /orders calls WITH SAME idempotency_key -> all 20 return same order_id!
    hdr_b = {"Authorization": f"Bearer {tok_b}"}
    httpx.post(
        f"{base_url}/cart/items",
        json={"dish_id": "D0001", "quantity": 2},
        headers=hdr_b,
        timeout=5.0,
    ).raise_for_status()
    conf_b = httpx.post(f"{base_url}/orders/preview", json={}, headers=hdr_b, timeout=5.0).json()[
        "confirmation_id"
    ]

    barrier_b = threading.Barrier(20)
    results_b: list[tuple[int, str]] = []
    lock_b = threading.Lock()

    def worker_safe_retry() -> None:
        with httpx.Client(timeout=15.0) as client:
            barrier_b.wait()
            resp = client.post(
                f"{base_url}/orders",
                json={"confirmation_id": conf_b, "idempotency_key": "shared-retry-key"},
                headers=hdr_b,
            )
            oid = resp.json().get("order_id", "")
            with lock_b:
                results_b.append((resp.status_code, str(oid)))

    threads_b = [threading.Thread(target=worker_safe_retry) for _ in range(20)]
    for t in threads_b:
        t.start()
    for t in threads_b:
        t.join()

    assert len(results_b) == 20
    assert all(sc in (200, 201) for sc, _ in results_b), results_b
    unique_order_ids = {oid for _, oid in results_b}
    assert len(unique_order_ids) == 1

    # Total rows across BOTH 20-thread storms must be exactly 2 orders (1 for A, 1 for B)
    with factory() as check_session:
        assert check_session.scalar(select(func.count(Order.id))) == 2
        assert check_session.scalar(select(func.count(OrderItem.id))) == 2


def test_mcp_place_order_safe_retry_returns_same_order(
    live_http_server: tuple[str, sessionmaker[Session]],
) -> None:
    base_url, factory = live_http_server
    with factory() as session:
        tok = create_eval_user_and_token(
            session, EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=1000)
        )

    async def _run() -> None:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as client:
            s = await client.call_tool("search_restaurants", {"limit": 1})
            assert s.structured_content is not None
            dish_id = s.structured_content["items"][0]["matching_dishes"][0]["id"]
            await client.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
            prev = await client.call_tool("preview_order", {})
            assert prev.structured_content is not None
            conf_id = prev.structured_content["confirmation_id"]

            first = await client.call_tool(
                "place_order",
                {"confirmation_id": conf_id, "idempotency_key": "mcp-retry-1"},
            )
            assert not first.is_error and first.structured_content is not None
            assert first.structured_content["idempotent_replay"] is False

            retry = await client.call_tool(
                "place_order",
                {"confirmation_id": conf_id, "idempotency_key": "mcp-retry-1"},
            )
            assert not retry.is_error and retry.structured_content is not None
            assert retry.structured_content["order_id"] == first.structured_content["order_id"]
            assert retry.structured_content["idempotent_replay"] is True

            # Plain call without idempotency_key still rejects reuse
            reuse = await client.call_tool(
                "place_order", {"confirmation_id": conf_id}, raise_on_error=False
            )
            assert reuse.is_error is True

    asyncio.run(_run())
