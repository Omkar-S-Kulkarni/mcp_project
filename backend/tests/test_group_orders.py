"""Tests for P39: expiring revocable group order links, guest safety, per-person split, and host-only checkout."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'group_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


def test_two_browsers_group_order_guest_isolation_and_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    clock_box = [datetime(2026, 6, 15, 8, 0, tzinfo=UTC)]  # 13:30 IST (open)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]

    # Find one open restaurant that has both a safe veg dish and a peanut dish.
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        safe_dish: Dish | None = None
        peanut_dish: Dish | None = None
        for rest in session.scalars(
            select(Restaurant).where(
                Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00"
            )
        ):
            dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == rest.id)))
            v_ok = next(
                (
                    d
                    for d in dishes
                    if d.veg_type == "veg"
                    and isinstance(d.allergens, list)
                    and len(d.allergens) == 0
                ),
                None,
            )
            p_dish = next(
                (d for d in dishes if "peanut" in (d.allergens or [])),
                None,
            )
            if v_ok is not None and p_dish is not None:
                safe_dish = v_ok
                peanut_dish = p_dish
                break
        assert safe_dish is not None and peanut_dish is not None
        safe_dish_id = safe_dish.id
        safe_dish_price = safe_dish.price_paise
        peanut_dish_id = peanut_dish.id
        rest_id = safe_dish.restaurant_id
    engine.dispose()

    try:
        # Browser 1 = Host (signed-up user with email + address, no peanut allergy)
        # Browser 2 = Guest (completely unauthenticated TestClient, no cookies/headers)
        with TestClient(app) as host_browser, TestClient(app) as guest_browser:
            r_signup = host_browser.post(
                "/api/auth/signup",
                json={
                    "email": "host-secret@example.com",
                    "password": "StrongPassword!123",
                    "display_name": "Aarav",
                    "address": "42 Secret Host Villa, Hyderabad",
                    "city": "Hyderabad",
                    "diet": "nonveg",
                },
            )
            assert r_signup.status_code == 201
            host_headers = {"X-CSRF-Token": r_signup.json()["csrf_token"]}

            # Host creates group order link
            r_create = host_browser.post(
                "/api/group-orders",
                headers=host_headers,
                json={"restaurant_id": rest_id, "expires_in_minutes": 60},
            )
            assert r_create.status_code == 201
            created = r_create.json()
            group_id = created["group"]["group_id"]
            join_token = created["join_token"]

            # Host adds 1 safe dish
            r_host_add = host_browser.post(
                f"/api/group-orders/{group_id}/items",
                headers=host_headers,
                json={"dish_id": safe_dish_id, "quantity": 1},
            )
            assert r_host_add.status_code == 200

            # Guest views group with NO account -> must NOT see host email or host address!
            r_guest_view = guest_browser.get(f"/api/group-orders/join/{join_token}")
            assert r_guest_view.status_code == 200
            raw_guest_text = r_guest_view.text
            assert "host-secret@example.com" not in raw_guest_text
            assert "42 Secret Host Villa" not in raw_guest_text
            assert "host_user_id" not in raw_guest_text

            # Guest tries to add a peanut dish under guest's OWN peanut allergy -> blocked (400)!
            r_guest_unsafe = guest_browser.post(
                f"/api/group-orders/join/{join_token}/items",
                json={
                    "guest_name": "Riya",
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "dish_id": peanut_dish_id,
                    "quantity": 1,
                },
            )
            assert r_guest_unsafe.status_code == 400

            # Guest adds 2 of safe_dish under guest's own diet/allergens
            r_guest_add = guest_browser.post(
                f"/api/group-orders/join/{join_token}/items",
                json={
                    "guest_name": "Riya",
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "dish_id": safe_dish_id,
                    "quantity": 2,
                },
            )
            assert r_guest_add.status_code == 200
            split_data = r_guest_add.json()["per_person_split"]
            by_name = {s["participant_name"]: s for s in split_data}
            assert by_name["Aarav"]["subtotal_paise"] == safe_dish_price
            assert by_name["Riya"]["subtotal_paise"] == safe_dish_price * 2

            # Guest CANNOT preview or place -> 401
            assert guest_browser.post(f"/api/group-orders/{group_id}/preview").status_code == 401
            assert (
                guest_browser.post(
                    f"/api/group-orders/{group_id}/place",
                    json={"confirmation_id": "fake"},
                ).status_code
                == 401
            )

            # Host previews and places
            r_prev = host_browser.post(
                f"/api/group-orders/{group_id}/preview", headers=host_headers
            )
            assert r_prev.status_code == 200
            conf_id = r_prev.json()["preview"]["confirmation_id"]

            r_place = host_browser.post(
                f"/api/group-orders/{group_id}/place",
                headers=host_headers,
                json={"confirmation_id": conf_id},
            )
            assert r_place.status_code == 201
            assert r_place.json()["order"]["status"] == "PLACED"
            assert r_place.json()["order"]["total_paise"] == safe_dish_price * 3
    finally:
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()


def test_group_order_link_revoke_and_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    clock_box = [datetime(2026, 6, 15, 8, 0, tzinfo=UTC)]
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]

    try:
        with TestClient(app) as host_browser, TestClient(app) as guest_browser:
            r_signup = host_browser.post(
                "/api/auth/signup",
                json={"email": "host2@example.com", "password": "StrongPassword!123"},
            )
            assert r_signup.status_code == 201
            headers = {"X-CSRF-Token": r_signup.json()["csrf_token"]}

            # 1) Create & revoke
            g1 = host_browser.post(
                "/api/group-orders", headers=headers, json={"expires_in_minutes": 60}
            ).json()
            gid1, tok1 = g1["group"]["group_id"], g1["join_token"]
            assert guest_browser.get(f"/api/group-orders/join/{tok1}").status_code == 200
            assert (
                host_browser.post(f"/api/group-orders/{gid1}/revoke", headers=headers).status_code
                == 200
            )
            r_revoked = guest_browser.get(f"/api/group-orders/join/{tok1}")
            assert r_revoked.status_code == 410
            assert r_revoked.json()["code"] == "GROUP_LINK_REVOKED"

            # 2) Create & expire
            g2 = host_browser.post(
                "/api/group-orders", headers=headers, json={"expires_in_minutes": 10}
            ).json()
            tok2 = g2["join_token"]
            clock_box[0] = clock_box[0] + timedelta(minutes=11)
            r_exp = guest_browser.get(f"/api/group-orders/join/{tok2}")
            assert r_exp.status_code == 410
            assert r_exp.json()["code"] == "GROUP_LINK_EXPIRED"
    finally:
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
