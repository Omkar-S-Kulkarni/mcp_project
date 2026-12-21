"""Exhaustive table-driven and Hypothesis property tests for GUIDE §6 safety engine."""

from __future__ import annotations

import json
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.main import create_app
from backend.app.api.orders import get_clock
from backend.app.core.safety import (
    ALLERGEN_SYNONYMS,
    CANONICAL_ALLERGENS,
    DIET_STRICTNESS,
    DishSafetyInput,
    SafetyConstraints,
    check_dish,
    evaluate_order_financials,
    inferred_allergens_from_name,
    merge_constraints,
    normalize_allergen,
)
from backend.app.db.models import Dish, Restaurant
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import get_db, make_engine

ALL_DISHES_DATA: list[dict[str, Any]] = json.loads(
    (DEFAULT_DATA_DIR / "dishes.json").read_text(encoding="utf-8")
)
ALL_DISH_INPUTS: list[DishSafetyInput] = [
    DishSafetyInput(
        id=str(d["id"]),
        name=str(d["name"]),
        veg_type=str(d["veg_type"]),
        jain_friendly=bool(d["jain_friendly"]),
        allergens=list(d["allergens"]),
    )
    for d in ALL_DISHES_DATA
]
IST = ZoneInfo("Asia/Kolkata")
OPEN_TIME = datetime(2026, 12, 21, 14, 0, tzinfo=IST).astimezone(UTC)


def test_every_dish_x_every_diet_zero_unsafe_results() -> None:
    """3,000 real dishes x 4 diets = 12,000 checks."""
    checked = 0
    for dish in ALL_DISH_INPUTS:
        declared = {normalize_allergen(a) for a in dish.allergens}
        inferred = inferred_allergens_from_name(dish.name)
        all_allergens = declared | inferred

        for diet in ("veg", "jain", "eggetarian", "nonveg"):
            res = check_dish(dish, SafetyConstraints(diet=diet))
            checked += 1
            if res.ok:
                if diet == "veg":
                    assert dish.veg_type == "veg", f"Unsafe veg pass: {dish}"
                    assert "egg" not in all_allergens, f"Egg slipped into veg: {dish}"
                elif diet == "jain":
                    assert dish.veg_type == "veg", f"Unsafe jain pass: {dish}"
                    assert dish.jain_friendly is True, f"Non-jain slipped in: {dish}"
                    assert "egg" not in all_allergens, f"Egg slipped into jain: {dish}"
                elif diet == "eggetarian":
                    assert dish.veg_type in ("veg", "egg"), f"Meat slipped into eggy: {dish}"
                else:
                    assert dish.veg_type in ("veg", "egg", "nonveg")
            else:
                assert len(res.violations) >= 1
                assert all(v.code and v.reason and v.detail for v in res.violations)
    assert checked == len(ALL_DISH_INPUTS) * 4


def test_every_dish_x_every_allergen_zero_unsafe_results() -> None:
    """3,000 real dishes x 8 canonical allergens = 24,000 checks."""
    checked = 0
    for dish in ALL_DISH_INPUTS:
        effective = {normalize_allergen(a) for a in dish.allergens} | inferred_allergens_from_name(
            dish.name
        )
        for allergen in CANONICAL_ALLERGENS:
            res = check_dish(dish, SafetyConstraints(diet="nonveg", allergens=(allergen,)))
            checked += 1
            if allergen in effective:
                assert res.ok is False, f"Allergen '{allergen}' slipped through: {dish}"
                assert any(v.code == "ALLERGEN_BLOCKED" for v in res.violations)
            else:
                assert res.ok is True, f"False block for '{allergen}': {dish} -> {res.violations}"
    assert checked == len(ALL_DISH_INPUTS) * len(CANONICAL_ALLERGENS)


@pytest.mark.parametrize(("raw", "expected"), sorted(ALLERGEN_SYNONYMS.items()))
def test_synonym_table_blocks_matching_dishes(raw: str, expected: str) -> None:
    assert normalize_allergen(raw) == expected
    assert normalize_allergen(f"  {raw.upper().replace('_', ' ')}  ") == expected
    dish = DishSafetyInput("D_SYN", "Test Dish", "nonveg", False, [expected])
    res = check_dish(dish, SafetyConstraints(diet="nonveg", allergens=(raw,)))
    assert res.ok is False
    assert res.violations[0].code == "ALLERGEN_BLOCKED"
    assert res.violations[0].reason == f"contains_{expected}"


@pytest.mark.parametrize(
    "bad_allergens",
    [
        None,
        "peanut",
        "",
        123,
        {"peanut": True},
        [None],
        [""],
        ["   "],
        [42],
        ["peanut", None],
    ],
)
def test_fail_closed_table_when_user_has_allergies(bad_allergens: Any) -> None:
    dish = DishSafetyInput("D_BAD", "Plain Rice", "veg", True, bad_allergens)
    res = check_dish(dish, SafetyConstraints(diet="veg", allergens=("peanut",)))
    assert res.ok is False
    assert any(v.code == "ALLERGEN_DATA_UNKNOWN" for v in res.violations)


@pytest.mark.parametrize(
    ("total_paise", "default_b", "req_b", "exp_hv", "exp_def", "exp_req", "exp_ok"),
    [
        (199_999, 500_00, None, False, True, False, True),
        (200_000, 300_000, None, False, False, False, True),  # exactly Rs 2,000 -> NOT over
        (200_001, 300_000, None, True, False, False, True),  # over Rs 2,000 -> requires confirm
        (35_000, 30_000, None, False, True, False, True),  # over default -> warn only
        (35_000, 50_000, 30_000, False, False, True, False),  # over request budget -> hard block
        (30_000, 50_000, 30_000, False, False, False, True),  # exact request budget -> allowed
    ],
)
def test_financial_rules_table(
    total_paise: int,
    default_b: int,
    req_b: int | None,
    exp_hv: bool,
    exp_def: bool,
    exp_req: bool,
    exp_ok: bool,
) -> None:
    res = evaluate_order_financials(
        total_paise,
        default_budget_paise=default_b,
        request_budget_paise=req_b,
    )
    assert res.requires_high_value_confirm is exp_hv
    assert res.exceeds_default_budget is exp_def
    assert res.exceeds_request_budget is exp_req
    assert res.ok is exp_ok
    if exp_def:
        assert any("default budget" in w for w in res.warnings)
    if exp_hv:
        assert any("confirm_high_value=true" in w for w in res.warnings)
    if not exp_ok:
        assert res.violations[0].code == "BUDGET_EXCEEDED"


def test_session_constraints_only_tighten_never_loosen() -> None:
    veg_peanut = SafetyConstraints(
        diet="veg",
        allergens=("peanut",),
        default_budget_paise=50_000,
        request_budget_paise=40_000,
    )
    # Trying to loosen diet to nonveg or increase request budget fails to loosen.
    attempted_loosen = merge_constraints(
        veg_peanut,
        session_diet="nonveg",
        session_allergens=("groundnut", "dairy"),
        session_request_budget_paise=90_000,
    )
    assert attempted_loosen.diet == "veg"
    assert attempted_loosen.allergens == ("dairy", "peanut")
    assert attempted_loosen.request_budget_paise == 40_000

    # Tightening to jain + lower request budget succeeds.
    tightened = merge_constraints(
        veg_peanut,
        session_diet="jain",
        session_request_budget_paise=25_000,
    )
    assert tightened.diet == "jain"
    assert tightened.request_budget_paise == 25_000


@settings(max_examples=200)
@given(
    prof_diet=st.sampled_from(["veg", "jain", "eggetarian", "nonveg"]),
    sess_diet=st.one_of(st.none(), st.sampled_from(["veg", "jain", "eggetarian", "nonveg"])),
    prof_allergens=st.lists(st.sampled_from(list(ALLERGEN_SYNONYMS.keys())), max_size=3),
    sess_allergens=st.lists(st.sampled_from(list(ALLERGEN_SYNONYMS.keys())), max_size=3),
    dish=st.sampled_from(ALL_DISH_INPUTS),
)
def test_monotonicity_property_session_never_loosens_safety(
    prof_diet: Any,
    sess_diet: Any,
    prof_allergens: list[str],
    sess_allergens: list[str],
    dish: DishSafetyInput,
) -> None:
    profile = SafetyConstraints(diet=prof_diet, allergens=tuple(prof_allergens))
    merged = merge_constraints(profile, session_diet=sess_diet, session_allergens=sess_allergens)
    assert DIET_STRICTNESS[merged.diet] >= DIET_STRICTNESS[profile.diet]
    assert set(normalize_allergen(a) for a in prof_allergens).issubset(set(merged.allergens))
    # Any dish allowed after merge MUST also have been allowed by the original profile.
    if check_dish(dish, merged).ok:
        assert check_dish(dish, profile).ok


@pytest.fixture()
def safety_api_env(tmp_path: Path) -> Generator[tuple[TestClient, Session], None, None]:
    db_url = f"sqlite:///{(tmp_path / 'p08.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)

    app = create_app()

    def override_get_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_clock] = lambda: lambda: OPEN_TIME
    client = TestClient(app)
    try:
        yield client, session
    finally:
        session.close()
        engine.dispose()


def test_rest_search_alternatives_and_request_budget_enforcement(
    safety_api_env: tuple[TestClient, Session],
) -> None:
    client, session = safety_api_env

    tok = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    # 1. Search with auth filters via checkDish (every returned restaurant has >= 1 safe dish).
    search = client.get("/restaurants", params={"city": "Bengaluru"}, headers=headers)
    assert search.status_code == 200
    assert search.json()["total"] >= 1
    for rest in search.json()["items"]:
        menu = client.get(f"/restaurants/{rest['id']}/menu", headers=headers)
        assert len(menu.json()["items"]) >= 1

    # 2. Unsafe add_to_cart returns reason AND safe alternatives from same restaurant.
    peanut_dish = next(
        d
        for d in session.scalars(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(True))
        ).all()
        if d.allergens and "peanut" in d.allergens
    )
    blocked = client.post(
        "/cart/items", json={"dish_id": peanut_dish.id, "quantity": 1}, headers=headers
    )
    assert blocked.status_code == 400
    body = blocked.json()
    assert body["code"] == "ALLERGEN_BLOCKED"
    assert isinstance(body["details"]["safe_alternatives"], list)
    assert len(body["details"]["safe_alternatives"]) >= 1

    # 3. Safe dish preview enforces request max_budget_rupees hard limit.
    safe_dish = session.get(Dish, body["details"]["safe_alternatives"][0]["dish_id"])
    assert safe_dish is not None
    assert (
        client.post(
            "/cart/items", json={"dish_id": safe_dish.id, "quantity": 1}, headers=headers
        ).status_code
        == 200
    )
    low_limit = max(1, (safe_dish.price_paise // 100) - 10)
    over_budget = client.post(
        "/orders/preview",
        json={"max_budget_rupees": low_limit},
        headers=headers,
    )
    assert over_budget.status_code == 400
    assert over_budget.json()["code"] == "BUDGET_EXCEEDED"
