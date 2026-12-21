"""P10 tests: location resolution, hand-computed haversine ETAs, breakdowns, and unknown cities."""

from __future__ import annotations

import asyncio
import math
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
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.commerce import (
    CITY_COORDS,
    SUPPORTED_CITY_NAMES,
    compute_eta_breakdown,
    haversine_km,
    resolve_user_location,
    unknown_city_message,
)
from backend.app.db.models import Dish, Profile, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token, resolve_user_from_token
from backend.app.services.cart import add_to_cart
from backend.app.services.orders import place_order, preview_order
from backend.app.services.restaurants import SearchParams, search_restaurants

IST = ZoneInfo("Asia/Kolkata")
OPEN_DAYTIME = datetime(2026, 12, 21, 19, 0, tzinfo=IST).astimezone(UTC)


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p10.db').as_posix()}"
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
def seeded_env(
    tmp_path: Path,
) -> Generator[tuple[TestClient, Session], None, None]:
    db_url = _seed_db(tmp_path)
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()

    app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: OPEN_DAYTIME
    client = TestClient(app)
    try:
        yield client, session
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture()
def live_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[str, str], None, None]:
    db_url = _seed_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    with get_session_factory()() as session:
        tok = create_eval_user_and_token(
            session,
            EvalTokenRequest(diet="veg", allergens=[], city="Hyderabad", budget=500),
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

    set_mcp_clock(lambda: OPEN_DAYTIME)
    try:
        yield base_url, tok
    finally:
        reset_mcp_clock()
        server.should_exit = True
        thread.join(timeout=5)
        get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


@pytest.mark.parametrize(
    (
        "prep_minutes",
        "rest_coords",
        "user_coords",
        "minutes_per_km",
        "expected_dist_km",
        "expected_travel",
        "expected_eta",
    ),
    [
        # 1. Zero distance (same coordinates): 0 km * 4 = 0m travel -> 20 + 0 = 20m
        pytest.param(20, (12.9716, 77.5946), (12.9716, 77.5946), 4.0, 0.0, 0, 20, id="same_point"),
        # 2. 0.05 deg north along meridian: 0.05 * pi/180 * 6371 = 5.5597 km -> round(22.24) = 22m
        pytest.param(
            15, (12.9716, 77.5946), (13.0216, 77.5946), 4.0, 5.56, 22, 37, id="meridian_5.56km"
        ),
        # 3. 0.02 deg east along equator: 0.02 * pi/180 * 6371 = 2.2239 km -> round(8.90) = 9m
        pytest.param(18, (0.0, 0.0), (0.0, 0.02), 4.0, 2.22, 9, 27, id="equator_2.22km"),
        # 4. 0.03 deg north at 3.0 min/km: 3.3358 km * 3 = 10.01 -> round = 10m -> 25 + 10 = 35m
        pytest.param(
            25, (12.9716, 77.5946), (13.0016, 77.5946), 3.0, 3.34, 10, 35, id="custom_rate_3.34km"
        ),
        # 5. Missing user coords -> fallback travel = 10m -> 15 + 10 = 25m
        pytest.param(15, (12.9716, 77.5946), None, 4.0, None, 10, 25, id="fallback_unknown"),
    ],
)
def test_five_hand_computed_etas_and_breakdown(
    prep_minutes: int,
    rest_coords: tuple[float, float],
    user_coords: tuple[float, float] | None,
    minutes_per_km: float,
    expected_dist_km: float | None,
    expected_travel: int,
    expected_eta: int,
) -> None:
    bd = compute_eta_breakdown(
        max_prep_minutes=prep_minutes,
        restaurant_coords=rest_coords,
        user_coords=user_coords,
        minutes_per_km=minutes_per_km,
    )
    assert bd.prep_minutes == prep_minutes
    assert bd.travel_minutes == expected_travel
    assert bd.eta_minutes == expected_eta
    assert bd.eta_minutes == bd.prep_minutes + bd.travel_minutes
    if expected_dist_km is None:
        assert bd.distance_km is None
        assert bd.location_source == "fallback"
        assert "fallback travel" in bd.summary
    else:
        assert bd.distance_km == pytest.approx(expected_dist_km, abs=0.01)
        assert f"{bd.distance_km:.2f} km" in bd.summary
        assert f"{prep_minutes}m prep + {expected_travel}m travel" in bd.summary

    # Double-check haversine agrees with direct spherical law of cosines on non-zero meridian case.
    if expected_dist_km == 5.56:
        direct = 6371.0 * math.radians(0.05)
        assert haversine_km(12.9716, 77.5946, 13.0216, 77.5946) == pytest.approx(direct, abs=1e-6)


def test_resolve_user_location_precedence_and_cross_city() -> None:
    # Explicit coords win over profile coords and city.
    loc_req = resolve_user_location(
        explicit_coords=(17.40, 78.50),
        profile_coords=(17.385, 78.4867),
        profile_city="Hyderabad",
        target_city="Hyderabad",
    )
    assert loc_req.source == "request_coords"
    assert loc_req.coords == (17.40, 78.50)

    # Same city uses saved profile coords.
    loc_prof = resolve_user_location(
        profile_coords=(17.41, 78.47),
        profile_city="Hyderabad",
        target_city="Hyderabad",
    )
    assert loc_prof.source == "profile_coords"
    assert loc_prof.coords == (17.41, 78.47)

    # Searching a different supported city switches to that city's center.
    loc_cross = resolve_user_location(
        profile_coords=(17.385, 78.4867),
        profile_city="Hyderabad",
        target_city="Mumbai",
    )
    assert loc_cross.source == "city_center"
    assert loc_cross.coords == CITY_COORDS["mumbai"]
    assert "Mumbai" in loc_cross.label

    # Profile with no coords falls back to city center.
    loc_city = resolve_user_location(profile_coords=None, profile_city="Pune")
    assert loc_city.source == "city_center"
    assert loc_city.coords == CITY_COORDS["pune"]

    # Unknown city yields fallback source and None coords.
    loc_unknown = resolve_user_location(
        profile_coords=(17.385, 78.4867),
        profile_city="Hyderabad",
        target_city="Atlantis",
    )
    assert loc_unknown.source == "fallback"
    assert loc_unknown.coords is None


def test_under_30_minutes_never_returns_slower_option(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env
    hyderabad = CITY_COORDS["hyderabad"]

    # Service-level check across Hyderabad using exact coords.
    resp = search_restaurants(
        session,
        SearchParams(city="Hyderabad", max_eta_minutes=30, open_only=True, limit=50),
        user_coords=hyderabad,
        now=OPEN_DAYTIME,
    )
    assert resp.total > 0
    for rest in resp.items:
        assert rest.estimated_eta_minutes is not None
        assert rest.estimated_eta_minutes <= 30
        assert rest.eta_breakdown is not None
        assert rest.eta_breakdown.eta_minutes == rest.estimated_eta_minutes
        assert rest.eta_breakdown.eta_minutes == (
            rest.eta_breakdown.prep_minutes + rest.eta_breakdown.travel_minutes
        )
        for dish in rest.matching_dishes:
            assert dish.eta_minutes is not None
            assert dish.eta_minutes <= 30

    # REST check with explicit user_lat/user_lng.
    api_resp = client.get(
        "/restaurants",
        params={
            "city": "Hyderabad",
            "max_eta_minutes": 30,
            "user_lat": hyderabad[0],
            "user_lng": hyderabad[1],
            "open_only": "true",
            "limit": 50,
        },
    )
    assert api_resp.status_code == 200
    body = api_resp.json()
    assert body["total"] == resp.total
    assert "coordinates" in body["location_used"]
    for item in body["items"]:
        assert item["estimated_eta_minutes"] <= 30
        assert item["eta_breakdown"]["location_source"] == "request_coords"

    # Providing only user_lat without user_lng returns 400.
    bad_coords = client.get("/restaurants", params={"user_lat": hyderabad[0]})
    assert bad_coords.status_code == 400


def test_unknown_city_returns_clear_message_rest_and_preview(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env
    rest_resp = client.get("/restaurants", params={"city": "Atlantis"})
    assert rest_resp.status_code == 200
    body = rest_resp.json()
    assert body["total"] == 0
    assert body["items"] == []
    assert body["note"] == unknown_city_message("Atlantis")
    for city in SUPPORTED_CITY_NAMES:
        assert city in body["note"]

    # Eval user with unknown city sees a fallback warning and breakdown in preview_order.
    tok = create_eval_user_and_token(
        session,
        EvalTokenRequest(diet="veg", allergens=[], city="Atlantis", budget=500),
    )
    user = resolve_user_from_token(session, tok)
    assert user is not None

    open_rest = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(True)))
    assert open_rest is not None
    veg_dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == open_rest.id, Dish.veg_type == "veg")
    )
    assert veg_dish is not None
    add_to_cart(session, user, dish_id=veg_dish.id, quantity=1, now=OPEN_DAYTIME)
    preview = preview_order(session, user, now=OPEN_DAYTIME)
    assert preview.eta_breakdown is not None
    assert preview.eta_breakdown.location_source == "fallback"
    assert preview.eta_breakdown.eta_minutes == preview.eta_minutes
    assert any("Unknown city 'Atlantis'" in w for w in preview.warnings)


def test_preview_and_place_use_max_prep_and_return_breakdown(
    seeded_env: tuple[TestClient, Session],
) -> None:
    _client, session = seeded_env
    tok = create_eval_user_and_token(
        session,
        EvalTokenRequest(diet="nonveg", allergens=[], city="Bengaluru", budget=2000),
    )
    user = resolve_user_from_token(session, tok)
    assert user is not None

    profile = session.scalar(select(Profile).where(Profile.user_id == user.user_id))
    assert profile is not None
    open_rest = session.scalar(
        select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
    )
    assert open_rest is not None
    dishes = list(
        session.scalars(
            select(Dish).where(Dish.restaurant_id == open_rest.id).order_by(Dish.prep_minutes.asc())
        ).all()
    )
    fast_dish, slow_dish = dishes[0], dishes[-1]
    assert slow_dish.prep_minutes > fast_dish.prep_minutes

    add_to_cart(session, user, dish_id=fast_dish.id, quantity=1, now=OPEN_DAYTIME)
    add_to_cart(session, user, dish_id=slow_dish.id, quantity=1, now=OPEN_DAYTIME)

    preview = preview_order(session, user, now=OPEN_DAYTIME)
    assert preview.eta_breakdown is not None
    assert preview.eta_breakdown.prep_minutes == slow_dish.prep_minutes
    assert preview.eta_breakdown.location_source == "profile_coords"
    assert preview.eta_breakdown.eta_minutes == preview.eta_minutes
    assert preview.eta_breakdown.distance_km is not None

    order = place_order(session, user, confirmation_id=preview.confirmation_id, now=OPEN_DAYTIME)
    assert order.eta_breakdown is not None
    assert order.eta_breakdown.eta_minutes == order.eta_minutes == preview.eta_minutes
    assert order.eta_breakdown.prep_minutes == slow_dish.prep_minutes


def test_mcp_under_30_minutes_and_unknown_city(live_mcp: tuple[str, str]) -> None:
    base_url, tok = live_mcp

    async def _run() -> None:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as client:
            # 1. Under 30 minutes returns only <= 30m options with eta_breakdown.
            fast = await client.call_tool(
                "search_restaurants",
                {"max_eta_minutes": 30, "limit": 8},
            )
            assert not fast.is_error
            f_data = fast.structured_content
            assert f_data is not None
            assert f_data["total"] > 0
            assert f_data["location_used"] is not None
            for item in f_data["items"]:
                assert item["estimated_eta_minutes"] <= 30
                assert item["eta_breakdown"] is not None
                assert item["eta_breakdown"]["eta_minutes"] <= 30
                assert "m prep +" in item["eta_breakdown"]["summary"]
                for d in item["matching_dishes"]:
                    assert d["eta_minutes"] <= 30

            # 2. Cross-city search switches reference location to target city center.
            mumbai = await client.call_tool(
                "search_restaurants",
                {"city": "Mumbai", "limit": 2},
            )
            assert not mumbai.is_error
            m_data = mumbai.structured_content
            assert m_data is not None
            assert m_data["total"] > 0
            assert m_data["location_used"] == "Mumbai center"
            assert m_data["items"][0]["estimated_eta_minutes"] < 120

            # 3. Unknown city gives a clear message listing supported cities.
            unk = await client.call_tool(
                "search_restaurants",
                {"city": "Atlantis"},
            )
            assert not unk.is_error
            u_data = unk.structured_content
            assert u_data is not None
            assert u_data["total"] == 0
            assert u_data["note"] == unknown_city_message("Atlantis")

    asyncio.run(_run())
