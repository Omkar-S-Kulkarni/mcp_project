"""P14 tests: profile onboarding/edit, immediate search & preview invalidation, MCP token CRUD."""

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
from backend.app.core.commerce import CITY_COORDS
from backend.app.db.models import Dish, Order, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock

BOTH_OPEN_IST = datetime(2026, 12, 21, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)


def _seed_db(tmp_path: Path, name: str = "p14.db") -> str:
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
def profile_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Session], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTH_RATE_LIMIT", "100")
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
def live_p14(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[str, None, None]:
    db_url = _seed_db(tmp_path, "p14_live.db")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AUTH_RATE_LIMIT", "100")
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


def test_profile_edit_updates_search_and_invalidates_open_preview(
    profile_env: tuple[TestClient, Session],
) -> None:
    client, session = profile_env

    # Sign up as nonveg user with no allergens in Bengaluru
    su = client.post(
        "/api/auth/signup",
        json={
            "email": "priya@example.com",
            "password": "PriyaStrongPassword9",
            "display_name": "Priya",
            "city": "Bengaluru",
            "address": "12 MG Road",
            "diet": "nonveg",
            "allergens": [],
            "budget": 800,
        },
    )
    assert su.status_code == 201
    csrf = su.json()["csrf_token"]
    csrf_hdr = {"X-CSRF-Token": csrf}

    # Profile GET reflects onboarding fields
    prof = client.get("/api/profile")
    assert prof.status_code == 200
    assert prof.json()["display_name"] == "Priya"
    assert prof.json()["city"] == "Bengaluru"
    assert prof.json()["lat"] == pytest.approx(CITY_COORDS["bengaluru"][0])
    assert prof.json()["default_budget_rupees"] == 800

    # Invalid half-coords fail 400
    bad_coords = client.patch("/api/profile", json={"lat": 12.9}, headers=csrf_hdr)
    assert bad_coords.status_code == 400

    # Nonveg search sees nonveg dishes
    s_nonveg = client.get(
        "/restaurants",
        params={"city": "Bengaluru", "open_only": "true", "limit": 50},
    ).json()
    nonveg_dish_count = sum(r["matching_safe_dishes"] for r in s_nonveg["items"])
    assert any(d["veg_type"] == "nonveg" for r in s_nonveg["items"] for d in r["matching_dishes"])

    # Add a safe veg dish and create an open order preview
    rest = session.scalar(
        select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
    )
    assert rest is not None
    veg_dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg")
    )
    assert veg_dish is not None
    assert (
        client.post(
            "/cart/items",
            json={"dish_id": veg_dish.id, "quantity": 1},
            headers=csrf_hdr,
        ).status_code
        == 200
    )
    prev = client.post("/orders/preview", json={}, headers=csrf_hdr)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Updating only display_name does NOT invalidate the open preview
    rename = client.patch("/api/profile", json={"display_name": "Priya K"}, headers=csrf_hdr)
    assert rename.status_code == 200
    assert rename.json()["safety_constraints_changed"] is False
    assert rename.json()["invalidated_previews"] == 0

    # Changing diet & allergens changes search immediately AND invalidates the open preview
    tighten = client.patch(
        "/api/profile",
        json={
            "diet": "jain",
            "allergens": ["groundnut"],
            "default_budget_rupees": 400,
        },
        headers=csrf_hdr,
    )
    assert tighten.status_code == 200
    t_body = tighten.json()
    assert t_body["profile"]["diet"] == "jain"
    assert t_body["profile"]["allergens"] == ["peanut"]
    assert t_body["profile"]["default_budget_rupees"] == 400
    assert t_body["safety_constraints_changed"] is True
    assert t_body["invalidated_previews"] == 1

    # Search immediately reflects Jain + peanut constraints
    s_jain = client.get(
        "/restaurants",
        params={"city": "Bengaluru", "open_only": "true", "limit": 50},
    ).json()
    jain_dish_count = sum(r["matching_safe_dishes"] for r in s_jain["items"])
    assert jain_dish_count < nonveg_dish_count
    for r in s_jain["items"]:
        for d in r["matching_dishes"]:
            assert d["veg_type"] == "veg"
            assert d["jain_friendly"] is True

    # The open preview is now invalid/expired and place_order fails
    place_old = client.post("/orders", json={"confirmation_id": conf_id}, headers=csrf_hdr)
    assert place_old.status_code == 409
    assert place_old.json()["code"] == "CONFIRMATION_EXPIRED"
    assert session.scalar(select(func.count(Order.id))) == 0

    # Changing city auto-updates coords to Mumbai center
    move = client.patch("/api/profile", json={"city": "Mumbai"}, headers=csrf_hdr)
    assert move.status_code == 200
    assert move.json()["profile"]["lat"] == pytest.approx(CITY_COORDS["mumbai"][0])
    assert move.json()["profile"]["lng"] == pytest.approx(CITY_COORDS["mumbai"][1])


def test_mcp_token_create_show_once_revoke_and_client_config(live_p14: str) -> None:
    base_url = live_p14

    async def _run() -> None:
        async with (
            httpx.AsyncClient(timeout=10.0) as http_a,
            httpx.AsyncClient(timeout=10.0) as http_b,
        ):
            # Sign up User A and User B
            su_a = await http_a.post(
                f"{base_url}/api/auth/signup",
                json={
                    "email": "mcp_a@example.com",
                    "password": "StrongPasswordA1",
                    "city": "Hyderabad",
                    "diet": "veg",
                },
            )
            assert su_a.status_code == 201
            csrf_a = su_a.json()["csrf_token"]

            su_b = await http_b.post(
                f"{base_url}/api/auth/signup",
                json={
                    "email": "mcp_b@example.com",
                    "password": "StrongPasswordB1",
                    "city": "Mumbai",
                    "diet": "veg",
                },
            )
            assert su_b.status_code == 201
            csrf_b = su_b.json()["csrf_token"]

            # Create MCP token -> raw token returned ONCE
            created = await http_a.post(
                f"{base_url}/api/tokens",
                json={"label": "Cursor Laptop", "expires_in_days": 30},
                headers={"X-CSRF-Token": csrf_a},
            )
            assert created.status_code == 201
            c_body = created.json()
            raw_token = c_body["token"]
            token_id = c_body["token_meta"]["id"]
            assert len(raw_token) >= 32
            assert c_body["token_meta"]["active"] is True

            # Listing tokens never reveals the raw token
            listed = await http_a.get(f"{base_url}/api/tokens")
            assert listed.status_code == 200
            assert len(listed.json()) == 1
            assert raw_token not in listed.text
            assert listed.json()[0]["label"] == "Cursor Laptop"

            # Client config endpoint returns valid Cursor, Claude Desktop, Inspector configs
            cfg_res = await http_a.get(f"{base_url}/api/tokens/client-config")
            assert cfg_res.status_code == 200
            cfg = cfg_res.json()
            assert cfg["mcp_url"] == f"{base_url}/mcp"
            cursor_parsed = json.loads(cfg["cursor_json"])
            assert cursor_parsed["mcpServers"]["twiggy-genie"]["type"] == "http"
            claude_parsed = json.loads(cfg["claude_desktop_json"])
            claude_srv = claude_parsed["mcpServers"]["twiggy-genie"]
            assert "mcp-remote" in claude_srv["args"]
            assert "Authorization:${AUTH_HEADER}" in claude_srv["args"]
            assert "--allow-http" in claude_srv["args"]
            assert claude_srv["env"]["AUTH_HEADER"].startswith("Bearer ")
            assert "--cli" in cfg["inspector_command"]
            assert "--transport http" in cfg["inspector_command"]

            # Active MCP token authenticates /mcp cleanly
            transport = StreamableHttpTransport(
                url=f"{base_url}/mcp",
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            async with Client(transport) as mcp_client:
                res = await mcp_client.call_tool("search_restaurants", {"limit": 2})
                assert not res.is_error
                assert res.structured_content is not None
                assert res.structured_content["city_filter"] == "Hyderabad"

            # User B cannot revoke User A's token
            cross_rev = await http_b.delete(
                f"{base_url}/api/tokens/{token_id}",
                headers={"X-CSRF-Token": csrf_b},
            )
            assert cross_rev.status_code == 404

            # User A revokes token -> immediate 401 on REST and /mcp
            rev = await http_a.delete(
                f"{base_url}/api/tokens/{token_id}",
                headers={"X-CSRF-Token": csrf_a},
            )
            assert rev.status_code == 200
            assert rev.json()["active"] is False
            assert rev.json()["revoked_at"] is not None

            async with httpx.AsyncClient(timeout=10.0) as anon:
                rest_after = await anon.get(
                    f"{base_url}/api/profile",
                    headers={"Authorization": f"Bearer {raw_token}"},
                )
                assert rest_after.status_code == 401

                mcp_after = await anon.post(
                    f"{base_url}/mcp",
                    headers={"Authorization": f"Bearer {raw_token}"},
                    json={},
                )
                assert mcp_after.status_code == 401

    asyncio.run(_run())
