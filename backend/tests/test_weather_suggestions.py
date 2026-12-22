"""Tests for P37: keyless weather API, TTL cache, weather-down fallback, safety, and hours."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.config import get_settings
from backend.app.db.models import Dish
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_engine, make_engine
from backend.app.services.weather import clear_weather_cache, fetch_weather_for_coords


def _seed_temp_db(tmp_path: Path) -> str:
    db_url = f"sqlite:///{(tmp_path / 'weather_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
    engine.dispose()
    return db_url


def test_weather_client_caches_and_falls_back_when_down() -> None:
    clear_weather_cache()
    calls = 0

    class _OkResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"current": {"temperature_2m": 24.5, "weather_code": 61}}

    def _fake_get(*args: Any, **kwargs: Any) -> _OkResp:
        nonlocal calls
        calls += 1
        return _OkResp()

    w1 = fetch_weather_for_coords(17.385, 78.4867, http_get=_fake_get)
    w2 = fetch_weather_for_coords(17.385, 78.4867, http_get=_fake_get)
    assert w1.condition == "rainy"
    assert w1.source == "open-meteo"
    assert w2.source == "cache"
    assert calls == 1

    clear_weather_cache()

    def _down_get(*args: Any, **kwargs: Any) -> Any:
        raise httpx.ConnectError("Open-Meteo unreachable")

    w_down = fetch_weather_for_coords(17.385, 78.4867, http_get=_down_get)
    assert w_down.source == "fallback"
    assert w_down.condition == "pleasant"
    assert w_down.temperature_c is None
    clear_weather_cache()


def test_suggestions_work_with_weather_down_and_enforce_safety_and_hours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = _seed_temp_db(tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()
    clear_weather_cache()

    # Force weather HTTP client to fail -> verifies weather-service-down fallback.
    monkeypatch.setattr(
        "backend.app.services.weather.httpx.get",
        lambda *args, **kwargs: (_ for _ in ()).throw(httpx.ConnectError("Weather down")),
    )

    clock_box = [datetime(2026, 6, 15, 8, 0, tzinfo=UTC)]  # 13:30 IST (lunch, open)
    app = create_app()
    app.dependency_overrides[get_clock] = lambda: lambda: clock_box[0]

    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        dishes_by_id = {d.id: d for d in session.scalars(select(Dish))}
    engine.dispose()

    try:
        with TestClient(app) as client:
            # 1) Veg + peanut allergy user in Hyderabad with weather down
            tok_veg = client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500},
            ).json()["token"]
            r_veg = client.get("/api/suggestions", headers={"Authorization": f"Bearer {tok_veg}"})
            assert r_veg.status_code == 200
            body_veg = r_veg.json()
            assert body_veg["weather_source"] == "fallback"
            assert body_veg["meal_window"] == "lunch"
            assert len(body_veg["suggestions"]) >= 1
            for item in body_veg["suggestions"]:
                d = dishes_by_id[item["dish_id"]]
                assert d.veg_type == "veg"
                assert isinstance(d.allergens, list) and "peanut" not in d.allergens

            # 2) Jain user -> only jain_friendly dishes
            tok_jain = client.post(
                "/api/eval/token",
                json={"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 500},
            ).json()["token"]
            r_jain = client.get("/api/suggestions", headers={"Authorization": f"Bearer {tok_jain}"})
            assert r_jain.status_code == 200
            for item in r_jain.json()["suggestions"]:
                d = dishes_by_id[item["dish_id"]]
                assert d.veg_type == "veg" and d.jain_friendly is True

            # 3) At 03:30 IST (all restaurants closed) -> zero suggestions
            clock_box[0] = datetime(2026, 6, 15, 22, 0, tzinfo=UTC)
            r_closed = client.get(
                "/api/suggestions", headers={"Authorization": f"Bearer {tok_veg}"}
            )
            assert r_closed.status_code == 200
            assert r_closed.json()["suggestions"] == []
    finally:
        clear_weather_cache()
        app.dependency_overrides.clear()
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
