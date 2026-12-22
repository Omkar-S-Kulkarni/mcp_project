"""Tests for P34: Safety receipt checks_passed and excluded dishes with reasons."""

from __future__ import annotations

from datetime import UTC, datetime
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


def test_order_preview_safety_receipt_lists_checks_and_excluded_dishes_with_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite:///{(tmp_path / 'receipt_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
        # Find an open restaurant that has BOTH a safe veg dish (no peanut) and a non-veg or peanut dish.
        safe_dish: Dish | None = None
        for rest in session.scalars(
            select(Restaurant).where(
                Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00"
            )
        ):
            dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id == rest.id)))
            veg_ok = next(
                (
                    d
                    for d in dishes
                    if d.veg_type == "veg"
                    and isinstance(d.allergens, list)
                    and len(d.allergens) == 0
                ),
                None,
            )
            unsafe_other = next(
                (d for d in dishes if d.veg_type == "nonveg" or "peanut" in (d.allergens or [])),
                None,
            )
            if veg_ok is not None and unsafe_other is not None:
                safe_dish = veg_ok
                break
        assert safe_dish is not None
        safe_dish_id = safe_dish.id
    engine.dispose()

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    fixed_now = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)  # 13:30 IST (open)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: fixed_now

    try:
        with TestClient(app) as client:
            tok = client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 1000},
            ).json()["token"]
            headers = {"Authorization": f"Bearer {tok}"}

            r_add = client.post(
                "/cart/items", headers=headers, json={"dish_id": safe_dish_id, "quantity": 1}
            )
            assert r_add.status_code == 200

            r_prev = client.post(
                "/orders/preview",
                headers=headers,
                json={"delivery_address": "10 Jubilee Hills"},
            )
            assert r_prev.status_code == 200
            receipt = r_prev.json()["safety_receipt"]
            assert receipt["all_passed"] is True
            assert len(receipt["checks_passed"]) >= 2
            assert len(receipt["excluded"]) >= 1
            first_excluded = receipt["excluded"][0]
            assert first_excluded["name"]
            assert len(first_excluded["violations"]) >= 1
            assert first_excluded["violations"][0]["reason"]
    finally:
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
