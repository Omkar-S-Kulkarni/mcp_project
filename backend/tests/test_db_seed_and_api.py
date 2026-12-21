"""Tests for SQLAlchemy models, Alembic migrations, validated seeding, and /restaurants API."""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.main import create_app
from backend.app.config import normalize_database_url
from backend.app.db.models import Dish, Profile, Restaurant, User
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir, seed_records
from backend.app.db.session import get_db, make_engine

EXPECTED_TABLES = {
    "users",
    "profiles",
    "tokens",
    "restaurants",
    "dishes",
    "carts",
    "cart_items",
    "confirmations",
    "orders",
    "order_items",
    "order_events",
    "chat_sessions",
    "messages",
}


def _alembic_config(db_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture()
def temp_db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture()
def migrated_session(temp_db_url: str) -> Generator[Session, None, None]:
    command.upgrade(_alembic_config(temp_db_url), "head")
    engine = make_engine(temp_db_url)
    session_local = sessionmaker(bind=engine, expire_on_commit=False)
    session = session_local()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_normalize_database_url() -> None:
    assert normalize_database_url("postgres://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert (
        normalize_database_url("postgresql+psycopg://u:p@host/db")
        == "postgresql+psycopg://u:p@host/db"
    )
    assert normalize_database_url("sqlite:///./local.db") == "sqlite:///./local.db"


def test_alembic_upgrade_downgrade_and_indexes(temp_db_url: str) -> None:
    cfg = _alembic_config(temp_db_url)
    command.upgrade(cfg, "head")

    engine = make_engine(temp_db_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert EXPECTED_TABLES.issubset(tables)

    rest_indexes = {idx["name"] for idx in inspector.get_indexes("restaurants")}
    assert "ix_restaurants_city_cuisine_open" in rest_indexes
    assert "ix_restaurants_city_rating" in rest_indexes

    dish_indexes = {idx["name"] for idx in inspector.get_indexes("dishes")}
    assert "ix_dishes_restaurant_diet_price" in dish_indexes
    assert "ix_dishes_price_paise" in dish_indexes

    order_indexes = {idx["name"] for idx in inspector.get_indexes("orders")}
    assert "ix_orders_user_placed" in order_indexes
    engine.dispose()

    command.downgrade(cfg, "base")
    engine = make_engine(temp_db_url)
    remaining = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES.isdisjoint(remaining)
    engine.dispose()

    command.upgrade(cfg, "head")
    engine = make_engine(temp_db_url)
    assert EXPECTED_TABLES.issubset(set(inspect(engine).get_table_names()))
    engine.dispose()


def test_seed_is_repeatable_and_converts_money_to_paise(migrated_session: Session) -> None:
    first = seed_from_dir(migrated_session, DEFAULT_DATA_DIR, strict=True)
    assert first.restaurants_inserted == 120
    assert first.restaurants_updated == 0
    assert first.restaurants_invalid == 0
    assert first.dishes_inserted == 3000
    assert first.dishes_updated == 0
    assert first.dishes_invalid == 0
    assert first.errors == []

    second = seed_from_dir(migrated_session, DEFAULT_DATA_DIR, strict=True)
    assert second.restaurants_inserted == 0
    assert second.restaurants_updated == 120
    assert second.restaurants_invalid == 0
    assert second.dishes_inserted == 0
    assert second.dishes_updated == 3000
    assert second.dishes_invalid == 0

    restaurants_count = migrated_session.query(Restaurant).count()
    dishes_count = migrated_session.query(Dish).count()
    assert restaurants_count == 120
    assert dishes_count == 3000

    source_dishes = json.loads((DEFAULT_DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    expected_paise = {d["id"]: d["price"] * 100 for d in source_dishes}
    for dish in migrated_session.scalars(select(Dish)).all():
        assert dish.price_paise == expected_paise[dish.id]

    # Empty allergen lists stay [] (distinct from NULL/unknown).
    d0001 = migrated_session.get(Dish, "D0001")
    assert d0001 is not None
    assert d0001.allergens == []


def test_seed_reports_bad_rows_and_strict_mode(migrated_session: Session) -> None:
    good_rest: dict[str, Any] = {
        "id": "R001",
        "name": "Good Diner",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "description": "Fresh food.",
        "lat": 12.97,
        "lng": 77.59,
        "rating": 4.5,
        "open_hours": "10:00-22:00",
        "is_open": True,
        "price_band": 2,
    }
    bad_rest_rating = {**good_rest, "id": "R002", "rating": 9.9}
    dup_rest = {**good_rest}

    good_dish: dict[str, Any] = {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Idli",
        "veg_type": "veg",
        "jain_friendly": True,
        "spice_level": 1,
        "allergens": [],
        "price": 120,
        "prep_minutes": 10,
        "rating": 4.2,
    }
    orphan_dish = {**good_dish, "id": "D0002", "restaurant_id": "R999"}
    bad_price_dish = {**good_dish, "id": "D0003", "price": -50}
    bad_veg_dish = {**good_dish, "id": "D0004", "veg_type": "vegan"}
    dup_dish = {**good_dish}

    # Strict mode reports errors and writes nothing.
    strict_res = seed_records(
        migrated_session,
        [good_rest, bad_rest_rating, dup_rest],
        [good_dish, orphan_dish, bad_price_dish, bad_veg_dish, dup_dish],
        strict=True,
    )
    assert strict_res.restaurants_invalid == 2
    assert strict_res.dishes_invalid == 4
    assert strict_res.restaurants_inserted == 0
    assert strict_res.dishes_inserted == 0
    assert migrated_session.query(Restaurant).count() == 0
    assert migrated_session.query(Dish).count() == 0

    # Non-strict mode still reports every invalid row and inserts valid rows only.
    res = seed_records(
        migrated_session,
        [good_rest, bad_rest_rating, dup_rest],
        [good_dish, orphan_dish, bad_price_dish, bad_veg_dish, dup_dish],
        strict=False,
    )
    assert res.restaurants_inserted == 1
    assert res.restaurants_invalid == 2
    assert res.dishes_inserted == 1
    assert res.dishes_invalid == 4
    assert len(res.errors) == 6
    reasons = " | ".join(e.reason for e in res.errors)
    assert "rating" in reasons
    assert "duplicate restaurant id" in reasons
    assert "unknown restaurant_id" in reasons
    assert "price" in reasons
    assert "veg_type" in reasons
    assert "duplicate dish id" in reasons
    assert migrated_session.query(Restaurant).count() == 1
    assert migrated_session.query(Dish).count() == 1


def test_profile_diet_check_constraint(migrated_session: Session) -> None:
    user = User(id="u1", email="u1@example.com")
    migrated_session.add(user)
    migrated_session.flush()
    migrated_session.add(
        Profile(
            id="p1",
            user_id="u1",
            address="MG Road",
            city="Bengaluru",
            diet="invalid_diet",
            allergens=[],
            default_budget_paise=50000,
        )
    )
    with pytest.raises(IntegrityError):
        migrated_session.commit()
    migrated_session.rollback()


def test_restaurants_api_filters_and_pagination(migrated_session: Session) -> None:
    seed_from_dir(migrated_session, DEFAULT_DATA_DIR, strict=True)
    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield migrated_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "database": "ok"}

    all_res = client.get("/restaurants")
    assert all_res.status_code == 200
    body = all_res.json()
    assert body["total"] == 120
    assert len(body["items"]) == 50
    assert body["cities"] == ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]

    city_res = client.get("/restaurants", params={"city": "bengaluru"})
    assert city_res.status_code == 200
    assert city_res.json()["total"] == 20
    assert all(item["city"] == "Bengaluru" for item in city_res.json()["items"])

    text_res = client.get("/restaurants", params={"q": "dosa", "city": "Bengaluru"})
    assert text_res.status_code == 200
    text_body = text_res.json()
    assert text_body["total"] >= 1
    assert all(
        "dosa" in (item["name"] + item["cuisine"] + item["description"]).lower()
        for item in text_body["items"]
    )

    page_res = client.get("/restaurants", params={"limit": 10, "offset": 10})
    assert page_res.status_code == 200
    assert len(page_res.json()["items"]) == 10
    assert page_res.json()["offset"] == 10

    bad_res = client.get("/restaurants", params={"limit": 500})
    assert bad_res.status_code == 422
