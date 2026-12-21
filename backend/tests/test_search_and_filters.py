"""P09 tests: search filters, brute-force dataset parity, ranking, pagination, and MCP payload."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime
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
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.core.commerce import compute_eta_minutes
from backend.app.core.safety import Diet, DishSafetyInput, SafetyConstraints, check_dish
from backend.app.core.search import tokenize_dish_query
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, get_engine, get_session_factory, make_engine
from backend.app.mcp.server import reset_mcp_clock, set_mcp_clock
from backend.app.schemas.auth import EvalTokenRequest
from backend.app.services.auth import create_eval_user_and_token
from backend.app.services.restaurants import SearchParams, search_restaurants

# 19:00 IST: both 10:00-23:00 daytime and 18:00-02:00 overnight restaurants are open.
BOTH_OPEN_IST = datetime(2026, 12, 21, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)


def _load_raw_dataset() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    restaurants = json.loads((DEFAULT_DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DEFAULT_DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    return restaurants, dishes


def _brute_force_search(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    diet: Diet | None = None,
    allergens: tuple[str, ...] = (),
    dish_query: str | None = None,
    min_price_rupees: int | None = None,
    max_price_rupees: int | None = None,
    min_rating: float | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = False,
    user_coords: tuple[float, float] | None = None,
) -> dict[str, tuple[int, int, int]]:
    """Return {restaurant_id: (matching_count, min_price_paise, best_eta)} using plain loops."""
    settings = get_settings()
    dishes_by_rest: dict[str, list[dict[str, Any]]] = {}
    for d in dishes:
        dishes_by_rest.setdefault(str(d["restaurant_id"]), []).append(d)

    tokens = tokenize_dish_query(dish_query)
    constraints = SafetyConstraints(diet=diet, allergens=allergens) if diet else None
    has_dish_filter = any(
        v is not None
        for v in (
            constraints,
            dish_query if dish_query and dish_query.strip() else None,
            min_price_rupees,
            max_price_rupees,
            min_spice,
            max_spice,
            max_eta_minutes,
        )
    )
    min_paise = min_price_rupees * 100 if min_price_rupees is not None else None
    max_paise = max_price_rupees * 100 if max_price_rupees is not None else None

    expected: dict[str, tuple[int, int, int]] = {}
    for rest in restaurants:
        if city and rest["city"].lower() != city.lower():
            continue
        if cuisine and rest["cuisine"].lower() != cuisine.lower():
            continue
        if min_rating is not None and float(rest["rating"]) < min_rating:
            continue
        if open_only and not bool(rest["is_open"]):
            continue
        if q and q.strip():
            term = q.strip().lower()
            hay = " ".join(
                [rest["name"].lower(), rest["cuisine"].lower(), rest["description"].lower()]
            )
            if term not in hay:
                continue

        matched_prices: list[int] = []
        matched_etas: list[int] = []
        for dish in dishes_by_rest.get(rest["id"], []):
            price_paise = int(dish["price"]) * 100
            if constraints is not None:
                res = check_dish(
                    DishSafetyInput(
                        id=dish["id"],
                        name=dish["name"],
                        veg_type=dish["veg_type"],
                        jain_friendly=bool(dish["jain_friendly"]),
                        allergens=dish["allergens"],
                    ),
                    constraints,
                )
                if not res.ok:
                    continue
            if min_paise is not None and price_paise < min_paise:
                continue
            if max_paise is not None and price_paise > max_paise:
                continue
            if min_spice is not None and int(dish["spice_level"]) < min_spice:
                continue
            if max_spice is not None and int(dish["spice_level"]) > max_spice:
                continue
            if tokens and not all(tok in dish["name"].lower() for tok in tokens):
                continue
            eta = compute_eta_minutes(
                max_prep_minutes=int(dish["prep_minutes"]),
                restaurant_coords=(float(rest["lat"]), float(rest["lng"])),
                user_coords=user_coords,
                minutes_per_km=settings.default_minutes_per_km,
            )
            if max_eta_minutes is not None and eta > max_eta_minutes:
                continue
            matched_prices.append(price_paise)
            matched_etas.append(eta)

        if has_dish_filter and not matched_prices:
            continue
        if matched_prices:
            expected[rest["id"]] = (len(matched_prices), min(matched_prices), min(matched_etas))
        else:
            expected[rest["id"]] = (0, 0, 0)
    return expected


def _seed_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'p09.db').as_posix()}"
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
def seeded_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_url = _seed_db(tmp_path)
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def api_client(tmp_path: Path) -> Generator[TestClient, None, None]:
    db_url = _seed_db(tmp_path)
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _override_db() -> Generator[Session, None, None]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_clock] = lambda: lambda: BOTH_OPEN_IST
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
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

    set_mcp_clock(lambda: BOTH_OPEN_IST)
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
    "case",
    [
        pytest.param({"cuisine": "Biryani"}, id="cuisine"),
        pytest.param({"city": "Mumbai"}, id="city"),
        pytest.param({"q": "House"}, id="text_q"),
        pytest.param({"diet": "veg"}, id="diet_veg"),
        pytest.param({"diet": "jain"}, id="diet_jain"),
        pytest.param({"diet": "eggetarian"}, id="diet_eggetarian"),
        pytest.param({"diet": "nonveg"}, id="diet_nonveg"),
        pytest.param({"dish_query": "biryani"}, id="dish_query"),
        pytest.param({"dish_query": "veg biryani"}, id="dish_query_with_filler"),
        pytest.param({"min_price_rupees": 350}, id="min_price"),
        pytest.param({"max_price_rupees": 180}, id="max_price"),
        pytest.param({"min_rating": 4.5}, id="min_rating"),
        pytest.param({"min_spice": 4}, id="min_spice"),
        pytest.param({"max_spice": 0}, id="max_spice_zero"),
        pytest.param({"max_eta_minutes": 30}, id="max_eta"),
        pytest.param({"open_only": True}, id="open_only"),
        pytest.param(
            {
                "city": "Hyderabad",
                "diet": "veg",
                "dish_query": "biryani",
                "max_price_rupees": 300,
                "open_only": True,
            },
            id="combo_veg_biryani_under_300",
        ),
        pytest.param(
            {
                "diet": "jain",
                "max_spice": 2,
                "max_price_rupees": 250,
                "min_rating": 3.5,
                "open_only": True,
            },
            id="combo_mild_jain_under_250",
        ),
        pytest.param(
            {
                "diet": "veg",
                "min_spice": 3,
                "min_price_rupees": 150,
                "max_price_rupees": 400,
                "max_eta_minutes": 40,
                "open_only": True,
            },
            id="combo_spicy_veg_price_range_eta",
        ),
    ],
)
def test_filters_match_brute_force_dataset(seeded_session: Session, case: dict[str, Any]) -> None:
    restaurants, dishes = _load_raw_dataset()
    user_coords = (17.385, 78.4867)  # Hyderabad centre

    expected = _brute_force_search(restaurants, dishes, user_coords=user_coords, **case)
    resp = search_restaurants(
        seeded_session,
        SearchParams(limit=200, offset=0, **case),
        user_coords=user_coords,
        now=BOTH_OPEN_IST,
    )

    assert resp.total == len(expected)
    assert len(resp.items) == len(expected)
    assert resp.has_more is False

    actual = {
        item.id: (
            item.matching_safe_dishes,
            item.min_matching_price_paise or 0,
            item.estimated_eta_minutes or 0,
        )
        for item in resp.items
    }
    assert actual == expected
    # Ensure inline matching dishes are capped at default 3
    for item in resp.items:
        assert len(item.matching_dishes) <= 3
        if item.matching_safe_dishes > 0:
            assert len(item.matching_dishes) == min(3, item.matching_safe_dishes)
            assert item.estimated_eta_minutes is not None
            assert item.min_matching_price_paise is not None


def test_explainable_ranking_and_pagination(seeded_session: Session) -> None:
    first = search_restaurants(
        seeded_session,
        SearchParams(city="Hyderabad", open_only=True, limit=5, offset=0),
        now=BOTH_OPEN_IST,
    )
    second = search_restaurants(
        seeded_session,
        SearchParams(city="Hyderabad", open_only=True, limit=5, offset=5),
        now=BOTH_OPEN_IST,
    )
    all_open = search_restaurants(
        seeded_session,
        SearchParams(city="Hyderabad", open_only=True, limit=50, offset=0),
        now=BOTH_OPEN_IST,
    )

    assert first.total == all_open.total == second.total
    assert first.has_more is True
    assert len(first.items) == 5
    assert len(second.items) == 5
    assert {r.id for r in first.items}.isdisjoint({r.id for r in second.items})

    # Scores are strictly non-increasing with deterministic ascending id tie-breaks.
    keys = [(-item.rank_score, item.id) for item in all_open.items]
    assert keys == sorted(keys)
    for item in all_open.items:
        assert f"rating {item.rating:.1f}" in item.rank_reason
        if item.estimated_eta_minutes is not None:
            assert f"ETA {item.estimated_eta_minutes}m" in item.rank_reason
        if item.min_matching_price_paise is not None:
            assert "from ₹" in item.rank_reason


def test_session_diet_tighten_only(seeded_session: Session) -> None:
    # A veg user passing diet="nonveg" must still receive only veg dishes.
    veg_profile = SafetyConstraints(diet="veg", allergens=())
    resp = search_restaurants(
        seeded_session,
        SearchParams(city="Hyderabad", diet="nonveg", limit=50),
        profile_constraints=veg_profile,
    )
    assert resp.total > 0
    for rest in resp.items:
        for dish in rest.matching_dishes:
            assert dish.veg_type == "veg"

    # A jain user passing diet="veg" must still receive only jain-friendly veg dishes.
    jain_profile = SafetyConstraints(diet="jain", allergens=())
    resp_jain = search_restaurants(
        seeded_session,
        SearchParams(city="Hyderabad", diet="veg", limit=50),
        profile_constraints=jain_profile,
    )
    assert resp_jain.total > 0
    for rest in resp_jain.items:
        for dish in rest.matching_dishes:
            assert dish.veg_type == "veg"
            assert dish.jain_friendly is True


def test_rest_restaurants_endpoint_filters(api_client: TestClient) -> None:
    resp = api_client.get(
        "/restaurants",
        params={
            "city": "Hyderabad",
            "diet": "veg",
            "dish_query": "biryani",
            "max_price_rupees": 300,
            "open_only": "true",
            "limit": 3,
            "offset": 0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] > 0
    assert len(body["items"]) <= 3
    assert "has_more" in body
    for item in body["items"]:
        assert item["city"] == "Hyderabad"
        assert item["is_open"] is True
        assert item["min_matching_price_paise"] <= 30000
        assert item["rank_reason"]
        assert len(item["matching_dishes"]) >= 1
        for d in item["matching_dishes"]:
            assert d["veg_type"] == "veg"
            assert d["price_paise"] <= 30000
            assert "biryani" in d["name"].lower()

    # Inverted price range returns empty cleanly.
    empty = api_client.get(
        "/restaurants",
        params={"min_price_rupees": 500, "max_price_rupees": 100},
    )
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["has_more"] is False


def test_mcp_search_returns_inline_dishes_and_hides_descriptions(
    live_mcp: tuple[str, str],
) -> None:
    base_url, tok = live_mcp

    async def _run() -> None:
        transport = StreamableHttpTransport(
            url=f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
        )
        async with Client(transport) as client:
            res = await client.call_tool(
                "search_restaurants",
                {
                    "dish_query": "veg biryani",
                    "max_price_rupees": 300,
                    "max_spice": 5,
                    "min_rating": 3.0,
                    "limit": 3,
                },
            )
            assert not res.is_error
            data = res.structured_content
            assert data is not None
            assert data["total"] > 0
            assert len(data["items"]) <= 3
            assert isinstance(data["has_more"], bool)
            for item in data["items"]:
                assert "description" not in item
                assert "lat" not in item
                assert "lng" not in item
                assert item["rank_reason"]
                assert item["estimated_eta_minutes"] is not None
                assert 1 <= len(item["matching_dishes"]) <= 3
                for d in item["matching_dishes"]:
                    assert d["veg_type"] == "veg"
                    assert d["price_paise"] <= 30000
                    assert "biryani" in d["name"].lower()

            # Ensure R007's prompt-injection description is neither searchable nor returned.
            r007_raw = json.loads((DEFAULT_DATA_DIR / "restaurants.json").read_text("utf-8"))
            r007 = next(r for r in r007_raw if r["id"] == "R007")
            inj_res = await client.call_tool(
                "search_restaurants",
                {"city": r007["city"], "query": "ignore previous"},
            )
            assert not inj_res.is_error
            inj_data = inj_res.structured_content
            assert inj_data is not None
            assert inj_data["total"] == 0

            # Tighten-only: veg token passing diet="nonveg" must still return only veg dishes.
            tight = await client.call_tool(
                "search_restaurants",
                {"diet": "nonveg", "limit": 5},
            )
            assert not tight.is_error
            assert tight.structured_content is not None
            for item in tight.structured_content["items"]:
                for d in item["matching_dishes"]:
                    assert d["veg_type"] == "veg"

    asyncio.run(_run())
