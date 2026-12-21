"""API tests for POST /api/eval/token, auth, menu filtering, and per-user cart rules."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.auth import SlidingWindowLimiter
from backend.app.api.clock import get_clock
from backend.app.api.main import create_app
from backend.app.core.security import hash_token
from backend.app.db.models import Dish, Restaurant, Token, User
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, make_engine

BOTH_OPEN_IST = datetime(2026, 12, 21, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(UTC)


@pytest.fixture()
def seeded_env(tmp_path: Path) -> Generator[tuple[TestClient, Session], None, None]:
    db_url = f"sqlite:///{(tmp_path / 'api_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = make_engine(db_url)
    session_local = sessionmaker(bind=engine, expire_on_commit=False)
    session = session_local()
    seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)

    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_clock] = lambda: lambda: BOTH_OPEN_IST
    try:
        with TestClient(app) as client:
            yield client, session
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


def _issue_token(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> str:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    assert isinstance(token, str) and len(token) >= 32
    return token


def _find_open_dish(
    session: Session,
    *,
    veg_type: str | None = None,
    jain: bool | None = None,
    has_allergen: str | None = None,
    no_allergens: bool = False,
    name_contains: str | None = None,
    exclude_restaurant_id: str | None = None,
) -> Dish:
    stmt = (
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.is_open.is_(True))
    )
    if veg_type is not None:
        stmt = stmt.where(Dish.veg_type == veg_type)
    if jain is not None:
        stmt = stmt.where(Dish.jain_friendly.is_(jain))
    if exclude_restaurant_id is not None:
        stmt = stmt.where(Dish.restaurant_id != exclude_restaurant_id)
    for dish in session.scalars(stmt.order_by(Dish.id.asc())).all():
        allergens = dish.allergens or []
        if has_allergen is not None and has_allergen not in allergens:
            continue
        if no_allergens and allergens:
            continue
        if name_contains is not None and name_contains.lower() not in dish.name.lower():
            continue
        return dish
    raise AssertionError("No matching dish found in seeded dataset")


def test_eval_token_supports_all_four_diets_and_stores_hash_only(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env
    tokens: list[str] = []
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        tok = _issue_token(client, diet=diet, allergens=["groundnut"], city="Mumbai", budget=450)
        tokens.append(tok)

    assert len(set(tokens)) == 4
    assert session.query(User).filter(User.is_eval.is_(True)).count() == 4

    # Raw tokens are never persisted; only hashes exist in DB.
    stored_hashes = {t.token_hash for t in session.scalars(select(Token)).all()}
    for tok in tokens:
        assert tok not in stored_hashes
        assert hash_token(tok) in stored_hashes

    # Validation rejects bad diet, zero budget, blank city, blank allergen.
    assert (
        client.post("/api/eval/token", json={"diet": "vegan", "city": "Delhi"}).status_code == 422
    )
    assert (
        client.post(
            "/api/eval/token", json={"diet": "veg", "city": "Delhi", "budget": 0}
        ).status_code
        == 422
    )
    assert client.post("/api/eval/token", json={"diet": "veg", "city": "   "}).status_code == 422
    assert (
        client.post(
            "/api/eval/token",
            json={"diet": "veg", "city": "Delhi", "allergens": ["  "]},
        ).status_code
        == 422
    )


def test_eval_token_rate_limiting(seeded_env: tuple[TestClient, Session]) -> None:
    client, _ = seeded_env
    # Replace limiter with small window for test speed.
    client.app.state.eval_token_limiter = SlidingWindowLimiter(max_requests=2, window_seconds=60)  # type: ignore[attr-defined]
    assert client.post("/api/eval/token", json={"diet": "veg", "city": "Delhi"}).status_code == 200
    assert client.post("/api/eval/token", json={"diet": "veg", "city": "Delhi"}).status_code == 200
    third = client.post("/api/eval/token", json={"diet": "veg", "city": "Delhi"})
    assert third.status_code == 429
    assert "Retry-After" in third.headers


def test_auth_rejects_missing_invalid_revoked_and_expired_tokens(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env
    assert client.get("/cart").status_code == 401
    assert client.get("/cart", headers={"Authorization": "Bearer bogus"}).status_code == 401
    assert (
        client.get("/restaurants/R001/menu", headers={"Authorization": "Bearer bogus"}).status_code
        == 401
    )

    revoked_tok = _issue_token(client)
    tok_row = session.scalar(select(Token).where(Token.token_hash == hash_token(revoked_tok)))
    assert tok_row is not None
    tok_row.revoked_at = datetime.now(UTC)
    session.commit()
    assert (
        client.get("/cart", headers={"Authorization": f"Bearer {revoked_tok}"}).status_code == 401
    )

    expired_tok = _issue_token(client)
    exp_row = session.scalar(select(Token).where(Token.token_hash == hash_token(expired_tok)))
    assert exp_row is not None
    exp_row.expires_at = BOTH_OPEN_IST - timedelta(seconds=10)
    session.commit()
    assert (
        client.get("/cart", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401
    )


def test_menu_endpoint_filters_by_constraints(seeded_env: tuple[TestClient, Session]) -> None:
    client, session = seeded_env
    # Unauthenticated menu browse returns all 25 dishes on R001.
    anon = client.get("/restaurants/R001/menu")
    assert anon.status_code == 200
    assert anon.json()["total_dishes"] == 25
    assert len(anon.json()["items"]) == 25
    assert anon.json()["excluded_count"] == 0

    # Authenticated Jain user sees only Jain-friendly veg dishes by default.
    jain_tok = _issue_token(client, diet="jain", city="Bengaluru")
    safe_menu = client.get(
        "/restaurants/R001/menu",
        headers={"Authorization": f"Bearer {jain_tok}"},
    )
    assert safe_menu.status_code == 200
    body = safe_menu.json()
    assert body["excluded_count"] > 0
    assert len(body["items"]) + body["excluded_count"] == 25
    assert all(
        item["veg_type"] == "veg" and item["jain_friendly"] is True for item in body["items"]
    )

    # safe_only=false returns all dishes with safe=false and violation reasons.
    full_menu = client.get(
        "/restaurants/R001/menu",
        params={"safe_only": "false"},
        headers={"Authorization": f"Bearer {jain_tok}"},
    )
    assert full_menu.status_code == 200
    assert len(full_menu.json()["items"]) == 25
    assert any(not item["safe"] and item["violations"] for item in full_menu.json()["items"])

    # Unknown restaurant returns typed 404.
    missing = client.get("/restaurants/R999/menu")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    assert session.query(Restaurant).count() == 120


def test_two_tokens_have_separate_carts_and_full_crud(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env
    token_a = _issue_token(client, diet="nonveg", city="Bengaluru")
    token_b = _issue_token(client, diet="nonveg", city="Bengaluru")
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    dish_a = _find_open_dish(session, veg_type="veg", no_allergens=True)
    dish_b = _find_open_dish(
        session, veg_type="veg", no_allergens=True, exclude_restaurant_id=dish_a.restaurant_id
    )

    add_a = client.post(
        "/cart/items", json={"dish_id": dish_a.id, "quantity": 2}, headers=headers_a
    )
    assert add_a.status_code == 200
    assert add_a.json()["item_count"] == 2
    assert add_a.json()["subtotal_paise"] == dish_a.price_paise * 2

    # Token B cart is completely unaffected and can add from a different restaurant.
    view_b_empty = client.get("/cart", headers=headers_b)
    assert view_b_empty.status_code == 200
    assert view_b_empty.json()["item_count"] == 0
    assert view_b_empty.json()["items"] == []

    add_b = client.post(
        "/cart/items", json={"dish_id": dish_b.id, "quantity": 1}, headers=headers_b
    )
    assert add_b.status_code == 200
    assert add_b.json()["restaurant_id"] == dish_b.restaurant_id

    # Update quantity on token A; token B stays untouched.
    patch_a = client.patch(f"/cart/items/{dish_a.id}", json={"quantity": 3}, headers=headers_a)
    assert patch_a.status_code == 200
    assert patch_a.json()["item_count"] == 3
    assert client.get("/cart", headers=headers_b).json()["items"][0]["dish_id"] == dish_b.id

    # Remove item from token A resets restaurant_id to None so A can switch restaurants.
    del_a = client.delete(f"/cart/items/{dish_a.id}", headers=headers_a)
    assert del_a.status_code == 200
    assert del_a.json()["restaurant_id"] is None
    assert del_a.json()["item_count"] == 0

    switch_a = client.post(
        "/cart/items", json={"dish_id": dish_b.id, "quantity": 1}, headers=headers_a
    )
    assert switch_a.status_code == 200
    assert switch_a.json()["restaurant_id"] == dish_b.restaurant_id

    # Clear cart explicitly.
    cleared = client.delete("/cart", headers=headers_a)
    assert cleared.status_code == 200
    assert cleared.json()["item_count"] == 0
    assert client.get("/cart", headers=headers_b).json()["item_count"] == 1


def test_allergen_diet_closed_and_one_restaurant_rules(
    seeded_env: tuple[TestClient, Session],
) -> None:
    client, session = seeded_env

    # Peanut allergy user (via synonym 'groundnut') cannot add peanut dish.
    peanut_tok = _issue_token(client, diet="nonveg", allergens=["groundnut"], city="Bengaluru")
    peanut_headers = {"Authorization": f"Bearer {peanut_tok}"}
    peanut_dish = _find_open_dish(session, has_allergen="peanut")
    blocked = client.post(
        "/cart/items", json={"dish_id": peanut_dish.id, "quantity": 1}, headers=peanut_headers
    )
    assert blocked.status_code == 400
    assert blocked.json()["code"] == "ALLERGEN_BLOCKED"
    assert client.get("/cart", headers=peanut_headers).json()["item_count"] == 0

    # Fish allergy user cannot add Fish Fry even though dataset allergens list is [].
    fish_tok = _issue_token(client, diet="nonveg", allergens=["fish"], city="Hyderabad")
    fish_headers = {"Authorization": f"Bearer {fish_tok}"}
    fish_dish = _find_open_dish(session, name_contains="Fish Fry")
    fish_blocked = client.post(
        "/cart/items", json={"dish_id": fish_dish.id, "quantity": 1}, headers=fish_headers
    )
    assert fish_blocked.status_code == 400
    assert fish_blocked.json()["code"] == "ALLERGEN_BLOCKED"

    # Veg user cannot add Chicken Kathi Roll (nonveg+egg) or Egg Fried Rice.
    veg_tok = _issue_token(client, diet="veg", city="Bengaluru")
    veg_headers = {"Authorization": f"Bearer {veg_tok}"}
    egg_dish = _find_open_dish(session, veg_type="egg")
    veg_blocked = client.post(
        "/cart/items", json={"dish_id": egg_dish.id, "quantity": 1}, headers=veg_headers
    )
    assert veg_blocked.status_code == 400
    assert veg_blocked.json()["code"] == "DIET_BLOCKED"

    # Eggetarian user CAN add Egg dish, CANNOT add nonveg dish.
    eggy_tok = _issue_token(client, diet="eggetarian", city="Bengaluru")
    eggy_headers = {"Authorization": f"Bearer {eggy_tok}"}
    assert (
        client.post(
            "/cart/items", json={"dish_id": egg_dish.id, "quantity": 1}, headers=eggy_headers
        ).status_code
        == 200
    )
    nonveg_dish = _find_open_dish(session, veg_type="nonveg")
    eggy_blocked = client.post(
        "/cart/items", json={"dish_id": nonveg_dish.id, "quantity": 1}, headers=eggy_headers
    )
    assert eggy_blocked.status_code == 400
    assert eggy_blocked.json()["code"] == "DIET_BLOCKED"

    # Closed restaurant (R013) rejects add_to_cart with CLOSED.
    closed_dish = session.scalar(select(Dish).where(Dish.restaurant_id == "R013").limit(1))
    assert closed_dish is not None
    any_tok = _issue_token(client, diet="nonveg", city="Bengaluru")
    any_headers = {"Authorization": f"Bearer {any_tok}"}
    closed_resp = client.post(
        "/cart/items", json={"dish_id": closed_dish.id, "quantity": 1}, headers=any_headers
    )
    assert closed_resp.status_code == 409
    assert closed_resp.json()["code"] == "CLOSED"

    # One-restaurant-per-cart rule rejects second restaurant without wiping first.
    first_dish = _find_open_dish(session, veg_type="veg", no_allergens=True)
    second_dish = _find_open_dish(
        session,
        veg_type="veg",
        no_allergens=True,
        exclude_restaurant_id=first_dish.restaurant_id,
    )
    assert (
        client.post(
            "/cart/items", json={"dish_id": first_dish.id, "quantity": 1}, headers=any_headers
        ).status_code
        == 200
    )
    conflict = client.post(
        "/cart/items", json={"dish_id": second_dish.id, "quantity": 1}, headers=any_headers
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CART_RESTAURANT_CONFLICT"
    still_there = client.get("/cart", headers=any_headers).json()
    assert still_there["restaurant_id"] == first_dish.restaurant_id
    assert still_there["items"][0]["dish_id"] == first_dish.id
