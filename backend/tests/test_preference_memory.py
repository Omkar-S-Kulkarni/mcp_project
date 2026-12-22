"""Tests for P33: time-aware preference memory ('your usual'), safety/hours re-check, clear, and never auto-order."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish, Order, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'pref_memory.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


def _place_order(
    client: TestClient,
    headers: dict[str, str],
    *,
    dish_id: str,
    clock_box: list[datetime],
    at_time: datetime,
) -> str:
    clock_box[0] = at_time
    assert client.delete("/cart", headers=headers).status_code == 200
    r_add = client.post("/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": 1})
    assert r_add.status_code == 200
    r_prev = client.post(
        "/orders/preview",
        headers=headers,
        json={"delivery_address": "10 Banjara Hills, Hyderabad"},
    )
    assert r_prev.status_code == 200
    conf_id = r_prev.json()["confirmation_id"]
    r_place = client.post(
        "/orders",
        headers=headers,
        json={"confirmation_id": conf_id, "delivery_address": "10 Banjara Hills, Hyderabad"},
    )
    assert r_place.status_code == 201
    return str(r_place.json()["order_id"])


def test_preference_memory_after_2_orders_time_aware_safety_hours_and_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    # 13:00 IST == 07:30 UTC (lunch, daytime open); 21:00 IST == 15:30 UTC (dinner, open)
    lunch_t1 = datetime(2026, 6, 15, 7, 30, tzinfo=UTC)
    lunch_t2 = datetime(2026, 6, 16, 7, 45, tzinfo=UTC)
    dinner_t1 = datetime(2026, 6, 15, 15, 30, tzinfo=UTC)
    dinner_t2 = datetime(2026, 6, 16, 15, 45, tzinfo=UTC)
    closed_time = datetime(2026, 6, 16, 22, 0, tzinfo=UTC)  # 03:30 IST (closed)

    clock_box = [lunch_t1]
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]

    # Find a peanut veg dish from an open restaurant (10:00-23:00) and a safe veg dish without peanut.
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        open_rests = {
            r.id: r
            for r in session.scalars(
                select(Restaurant).where(
                    Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00"
                )
            )
        }
        peanut_dish = next(
            d
            for d in session.scalars(select(Dish))
            if d.restaurant_id in open_rests
            and d.veg_type == "veg"
            and "peanut" in (d.allergens or [])
        )
        safe_dinner_dish = next(
            d
            for d in session.scalars(select(Dish))
            if d.restaurant_id in open_rests
            and d.veg_type == "veg"
            and d.id != peanut_dish.id
            and isinstance(d.allergens, list)
            and len(d.allergens) == 0
        )
    engine.dispose()

    try:
        with TestClient(app) as client:
            # Sign up a real user so we can also update allergens via PATCH /api/profile.
            r_signup = client.post(
                "/api/auth/signup",
                json={
                    "email": "usual-user@example.com",
                    "password": "StrongPassword!123",
                    "city": "Hyderabad",
                    "diet": "veg",
                },
            )
            assert r_signup.status_code == 201
            csrf = r_signup.json()["csrf_token"]
            headers = {"X-CSRF-Token": csrf}

            # 0 orders -> no usual
            p0 = client.get("/api/profile/preferences")
            assert p0.status_code == 200
            assert p0.json()["has_usual"] is False

            # 1 order -> still no usual
            _place_order(
                client, headers, dish_id=peanut_dish.id, clock_box=clock_box, at_time=lunch_t1
            )
            p1 = client.get("/api/profile/preferences")
            assert p1.status_code == 200
            assert p1.json()["has_usual"] is False

            # 2nd order -> usual is now suggested!
            _place_order(
                client, headers, dish_id=peanut_dish.id, clock_box=clock_box, at_time=lunch_t2
            )
            clock_box[0] = datetime(2026, 6, 17, 8, 0, tzinfo=UTC)  # 13:30 IST (lunch)
            p2 = client.get("/api/profile/preferences")
            assert p2.status_code == 200
            body2 = p2.json()
            assert body2["has_usual"] is True
            assert body2["meal_window"] == "lunch"
            assert body2["suggestion"]["items"][0]["dish_id"] == peanut_dish.id
            assert body2["suggestion"]["order_count"] == 2

            # Never auto-order: checking preferences must NOT create an extra order.
            check_engine = make_engine(db_url)
            try:
                with Session(check_engine) as s:
                    assert len(list(s.scalars(select(Order)))) == 2
            finally:
                check_engine.dispose()

            # Place 2 dinner orders for safe_dinner_dish -> time-aware picks dinner at dinner & lunch at lunch.
            _place_order(
                client, headers, dish_id=safe_dinner_dish.id, clock_box=clock_box, at_time=dinner_t1
            )
            _place_order(
                client, headers, dish_id=safe_dinner_dish.id, clock_box=clock_box, at_time=dinner_t2
            )
            clock_box[0] = datetime(2026, 6, 17, 15, 45, tzinfo=UTC)  # 21:15 IST (dinner)
            p_dinner = client.get("/api/profile/preferences")
            assert p_dinner.json()["has_usual"] is True
            assert p_dinner.json()["meal_window"] == "dinner"
            assert p_dinner.json()["suggestion"]["items"][0]["dish_id"] == safe_dinner_dish.id

            # Re-run opening hours: at 03:30 IST all 10:00-23:00 restaurants are closed -> hidden.
            clock_box[0] = closed_time
            p_closed = client.get("/api/profile/preferences")
            assert p_closed.json()["has_usual"] is False

            # Add peanut allergy -> back at lunch, the unsafe peanut usual disappears!
            clock_box[0] = datetime(2026, 6, 17, 8, 0, tzinfo=UTC)  # 13:30 IST
            r_patch = client.patch(
                "/api/profile",
                headers=headers,
                json={"allergens": ["peanut"]},
            )
            assert r_patch.status_code == 200
            p_after_allergy = client.get("/api/profile/preferences")
            assert p_after_allergy.status_code == 200
            after_body = p_after_allergy.json()
            if after_body["has_usual"]:
                assert after_body["suggestion"]["items"][0]["dish_id"] != peanut_dish.id

            # Clear preference memory -> disappears immediately.
            r_clear = client.delete("/api/profile/preferences", headers=headers)
            assert r_clear.status_code == 200
            assert r_clear.json()["cleared"] is True
            p_cleared = client.get("/api/profile/preferences")
            assert p_cleared.json()["has_usual"] is False
    finally:
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
