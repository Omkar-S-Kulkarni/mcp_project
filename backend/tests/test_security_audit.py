"""P15 tests: cross-user isolation across all REST endpoints & MCP tools, XSS, bounds, CORS, secrets."""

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
from backend.app.config import Settings, get_settings
from backend.app.core.security import redact_secrets, sanitize_untrusted_text
from backend.app.db.models import Dish, Order, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock

BOTH_OPEN_IST = datetime(2026, 12, 21, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)


def _seed_db(tmp_path: Path, name: str = "p15.db") -> str:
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
def audit_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Session], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTH_RATE_LIMIT", "100")
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT", "100")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, *, null")
    get_settings.cache_clear()

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: BOTH_OPEN_IST
    try:
        with TestClient(app) as client:
            yield client, session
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
def live_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[str, None, None]:
    db_url = _seed_db(tmp_path, "p15_live.db")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTH_RATE_LIMIT", "100")
    monkeypatch.setenv("EVAL_TOKEN_RATE_LIMIT", "100")
    get_settings.cache_clear()
    get_engine.cache_clear()

    set_mcp_clock(lambda: BOTH_OPEN_IST)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: BOTH_OPEN_IST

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

    try:
        yield base_url
    finally:
        reset_mcp_clock()
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


def test_cross_user_isolation_across_all_rest_endpoints(
    audit_env: tuple[TestClient, Session],
) -> None:
    client, session = audit_env

    # Create Victim (User A) and Attacker (User B) with Bearer eval tokens & registered accounts
    tok_a = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 600},
    ).json()["token"]
    tok_b = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 2000},
    ).json()["token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    rest = session.scalar(
        select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
    )
    assert rest is not None
    veg_dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg")
    )
    assert veg_dish is not None

    # User A builds a cart; while B's cart is empty, B cannot mutate or delete A's cart item
    assert (
        client.post(
            "/cart/items", json={"dish_id": veg_dish.id, "quantity": 1}, headers=hdr_a
        ).status_code
        == 200
    )
    assert (
        client.patch(f"/cart/items/{veg_dish.id}", json={"quantity": 5}, headers=hdr_b).status_code
        == 404
    )
    assert client.delete(f"/cart/items/{veg_dish.id}", headers=hdr_b).status_code == 404
    assert client.get("/cart", headers=hdr_a).json()["item_count"] == 1
    assert client.get("/cart", headers=hdr_b).json()["item_count"] == 0

    prev_a = client.post("/orders/preview", json={}, headers=hdr_a)
    assert prev_a.status_code == 200
    conf_a = prev_a.json()["confirmation_id"]

    # User B adds item to B's own cart, then tries to hijack User A's confirmation_id -> 403
    assert (
        client.post(
            "/cart/items", json={"dish_id": veg_dish.id, "quantity": 1}, headers=hdr_b
        ).status_code
        == 200
    )
    hijack_place = client.post("/orders", json={"confirmation_id": conf_a}, headers=hdr_b)
    assert hijack_place.status_code == 403
    assert hijack_place.json()["code"] == "CONFIRMATION_INVALID"

    # User A places order cleanly -> confirmation belongs only to A
    order_a_res = client.post("/orders", json={"confirmation_id": conf_a}, headers=hdr_a)
    assert order_a_res.status_code == 201
    order_a_id = order_a_res.json()["order_id"]

    # User B cannot see A's order in list, get, advance, or cancel
    assert client.get("/orders", headers=hdr_b).json() == []
    assert client.get(f"/orders/{order_a_id}", headers=hdr_b).status_code == 404
    assert client.post(f"/orders/{order_a_id}/advance", json={}, headers=hdr_b).status_code == 404
    assert client.post(f"/orders/{order_a_id}/cancel", json={}, headers=hdr_b).status_code == 404

    # User A can still see their own order unchanged (PLACED, 1 order total)
    assert client.get(f"/orders/{order_a_id}", headers=hdr_a).json()["status"] == "PLACED"
    assert session.scalar(select(func.count(Order.id))) == 1


def test_cross_user_isolation_across_all_mcp_tools(live_audit: str) -> None:
    base_url = live_audit

    async def _run() -> None:
        async with (
            httpx.AsyncClient(timeout=10.0) as http_a,
            httpx.AsyncClient(timeout=10.0) as http_b,
        ):
            su_a = await http_a.post(
                f"{base_url}/api/auth/signup",
                json={
                    "email": "aud_a@example.com",
                    "password": "StrongPasswordA1",
                    "city": "Hyderabad",
                    "diet": "veg",
                    "allergens": ["peanut"],
                },
            )
            csrf_a = su_a.json()["csrf_token"]
            tok_a = (
                await http_a.post(
                    f"{base_url}/api/tokens",
                    json={"label": "A"},
                    headers={"X-CSRF-Token": csrf_a},
                )
            ).json()["token"]
            tok_a_id = (await http_a.get(f"{base_url}/api/tokens")).json()[0]["id"]

            su_b = await http_b.post(
                f"{base_url}/api/auth/signup",
                json={
                    "email": "aud_b@example.com",
                    "password": "StrongPasswordB1",
                    "city": "Hyderabad",
                    "diet": "nonveg",
                    "allergens": [],
                },
            )
            csrf_b = su_b.json()["csrf_token"]
            tok_b = (
                await http_b.post(
                    f"{base_url}/api/tokens",
                    json={"label": "B"},
                    headers={"X-CSRF-Token": csrf_b},
                )
            ).json()["token"]

            # User B cannot read or revoke User A's MCP token or update User A's profile
            assert len((await http_b.get(f"{base_url}/api/tokens")).json()) == 1
            assert (
                await http_b.delete(
                    f"{base_url}/api/tokens/{tok_a_id}",
                    headers={"X-CSRF-Token": csrf_b},
                )
            ).status_code == 404

            tr_a = StreamableHttpTransport(
                url=f"{base_url}/mcp", headers={"Authorization": f"Bearer {tok_a}"}
            )
            tr_b = StreamableHttpTransport(
                url=f"{base_url}/mcp", headers={"Authorization": f"Bearer {tok_b}"}
            )

            async with Client(tr_a) as mcp_a, Client(tr_b) as mcp_b:
                # Pick a safe veg Hyderabad dish for User A
                s_a = await mcp_a.call_tool(
                    "search_restaurants",
                    {"dish_query": "biryani", "limit": 1},
                )
                assert s_a.structured_content is not None
                dish_id = s_a.structured_content["items"][0]["matching_dishes"][0]["id"]

                await mcp_a.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
                prev_a = await mcp_a.call_tool("preview_order", {})
                assert prev_a.structured_content is not None
                conf_a = prev_a.structured_content["confirmation_id"]

                # User B's view_cart does not see User A's items
                cart_b = await mcp_b.call_tool("view_cart", {})
                assert cart_b.structured_content is not None
                assert cart_b.structured_content["item_count"] == 0

                # User B adds dish to B's cart and attempts to place with User A's confirmation_id
                await mcp_b.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
                hijack = await mcp_b.call_tool(
                    "place_order",
                    {"confirmation_id": conf_a},
                    raise_on_error=False,
                )
                assert hijack.is_error is True
                assert json.loads(hijack.content[0].text)["code"] == "CONFIRMATION_INVALID"  # type: ignore[union-attr]

                # User A places order cleanly
                placed_a = await mcp_a.call_tool("place_order", {"confirmation_id": conf_a})
                assert placed_a.structured_content is not None
                order_a_id = placed_a.structured_content["order_id"]

                # User B cannot track or cancel User A's order via MCP
                tr_err = await mcp_b.call_tool(
                    "track_order", {"order_id": order_a_id}, raise_on_error=False
                )
                assert tr_err.is_error is True
                assert json.loads(tr_err.content[0].text)["code"] == "NOT_FOUND"  # type: ignore[union-attr]

                cn_err = await mcp_b.call_tool(
                    "cancel_order", {"order_id": order_a_id}, raise_on_error=False
                )
                assert cn_err.is_error is True
                assert json.loads(cn_err.content[0].text)["code"] == "NOT_FOUND"  # type: ignore[union-attr]

                # Oversized MCP tool arguments are rejected by FastMCP Pydantic schema validation.
                oversized_mcp = await mcp_b.call_tool(
                    "add_to_cart", {"dish_id": "D" * 100}, raise_on_error=False
                )
                assert oversized_mcp.is_error is True

            # Thread ID isolation: User B cannot resume a chat session_id belonging to User A.
            from backend.app.agent.service import _thread_id

            assert _thread_id("user-a", "shared-sid") != _thread_id("user-b", "shared-sid")

    asyncio.run(_run())


def test_xss_dataset_scan_web_sinks_and_prompt_injection_guards() -> None:
    # 1. Zero raw HTML/script payloads in dataset values
    restaurants = json.loads((DEFAULT_DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DEFAULT_DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    for item in restaurants + dishes:
        for val in item.values():
            if isinstance(val, str):
                low = val.lower()
                assert "<script" not in low
                assert "javascript:" not in low
                assert "onerror=" not in low

    # 2. Zero unsafe HTML sinks in Next.js UI components
    web_src = Path("web/src")
    for tsx_file in web_src.rglob("*.ts*"):
        text = tsx_file.read_text(encoding="utf-8")
        assert "dangerouslySetInnerHTML" not in text
        assert ".innerHTML" not in text
        assert "document.write" not in text

    assert sanitize_untrusted_text("Hi\x00\n\t there", max_length=20) == "Hi there"


def test_oversized_inputs_cors_security_headers_and_secret_redaction(
    audit_env: tuple[TestClient, Session],
) -> None:
    client, _session = audit_env

    # 1. Security headers present on responses + CORS blocks wildcard and untrusted origins
    h = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert h.status_code == 200
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"
    assert h.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "access-control-allow-origin" not in h.headers

    ok_cors = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert ok_cors.headers.get("access-control-allow-origin") == "http://localhost:3000"

    settings = Settings(cors_origins="http://localhost:3000, *, null, ftp://bad")
    assert settings.cors_origin_list == ["http://localhost:3000"]

    # 2. Oversized HTTP body rejected with 413 PAYLOAD_TOO_LARGE
    huge_body = json.dumps({"message": "x" * 150_000})
    too_big = client.post(
        "/chat",
        content=huge_body,
        headers={"Content-Type": "application/json"},
    )
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "PAYLOAD_TOO_LARGE"

    # 3. Validation rejects oversized fields cleanly with 422
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    assert client.post("/chat", json={"message": "a" * 2001}, headers=hdr).status_code == 422
    assert client.get("/restaurants", params={"q": "x" * 201}).status_code == 422
    assert client.get("/restaurants", params={"offset": 10001}).status_code == 422
    assert client.get(f"/restaurants/{'R' * 20}/menu").status_code == 422

    # 4. Secrets never leak in Settings repr or redact_secrets
    secret_settings = Settings(
        openrouter_api_key="sk-or-v1-secretvalue123456",
        groq_api_key="gsk_secretvalue123456",
        token_pepper="supersecretpepper",
    )
    r_str = repr(secret_settings)
    assert "sk-or-v1-secretvalue123456" not in r_str
    assert "gsk_secretvalue123456" not in r_str
    assert "supersecretpepper" not in r_str

    masked = redact_secrets(
        "Authorization: Bearer tok_abc123 key=sk-or-v1-secretvalue123456",
        secret_settings.secret_values(),
    )
    assert "tok_abc123" not in masked
    assert "sk-or-v1-secretvalue123456" not in masked
