"""Unit and property tests for pure safety engine (checkDish) and token hashing."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from backend.app.core.safety import (
    DishSafetyInput,
    SafetyConstraints,
    check_dish,
    checkDish,
    normalize_allergen,
    normalize_allergens,
)
from backend.app.core.security import generate_raw_token, hash_token, verify_token_hash


def test_allergen_synonym_normalization() -> None:
    assert normalize_allergen("Groundnut") == "peanut"
    assert normalize_allergen("mungfali") == "peanut"
    assert normalize_allergen("Paneer") == "dairy"
    assert normalize_allergen(" curd ") == "dairy"
    assert normalize_allergen("kaju") == "tree_nut"
    assert normalize_allergen("Tree Nuts") == "tree_nut"
    assert normalize_allergen("prawns") == "shellfish"
    assert normalize_allergen("machli") == "fish"
    assert normalize_allergens(["groundnut", "PEANUT", "curd", "paneer"]) == ("dairy", "peanut")


def test_check_dish_all_four_diets_and_egg_cases() -> None:
    jain_veg = DishSafetyInput("D1", "Idli Sambar", "veg", True, [])
    non_jain_veg = DishSafetyInput("D2", "Masala Dosa", "veg", False, [])
    egg_dish = DishSafetyInput("D3", "Egg Fried Rice", "egg", False, ["egg", "soy"])
    kathi_roll = DishSafetyInput("D4", "Chicken Kathi Roll", "nonveg", False, ["gluten", "egg"])
    veg_with_hidden_egg = DishSafetyInput("D5", "Mysterious Veg Cake", "veg", False, ["egg"])

    # veg
    assert checkDish(jain_veg, SafetyConstraints("veg")).ok is True
    assert checkDish(non_jain_veg, SafetyConstraints("veg")).ok is True
    assert checkDish(egg_dish, SafetyConstraints("veg")).ok is False
    assert checkDish(kathi_roll, SafetyConstraints("veg")).ok is False
    res = checkDish(veg_with_hidden_egg, SafetyConstraints("veg"))
    assert res.ok is False
    assert res.violations[0].code == "DIET_BLOCKED"

    # jain
    assert checkDish(jain_veg, SafetyConstraints("jain")).ok is True
    assert checkDish(non_jain_veg, SafetyConstraints("jain")).ok is False
    assert checkDish(egg_dish, SafetyConstraints("jain")).ok is False
    assert checkDish(kathi_roll, SafetyConstraints("jain")).ok is False

    # eggetarian
    assert checkDish(jain_veg, SafetyConstraints("eggetarian")).ok is True
    assert checkDish(egg_dish, SafetyConstraints("eggetarian")).ok is True
    assert checkDish(kathi_roll, SafetyConstraints("eggetarian")).ok is False

    # nonveg
    assert checkDish(jain_veg, SafetyConstraints("nonveg")).ok is True
    assert checkDish(egg_dish, SafetyConstraints("nonveg")).ok is True
    assert checkDish(kathi_roll, SafetyConstraints("nonveg")).ok is True


def test_fail_closed_on_missing_or_unparseable_allergens() -> None:
    bad_dishes = [
        DishSafetyInput("D1", "Mystery Bowl", "veg", True, None),
        DishSafetyInput("D2", "Mystery Bowl", "veg", True, "peanut,dairy"),
        DishSafetyInput("D3", "Mystery Bowl", "veg", True, [123]),
        DishSafetyInput("D4", "Mystery Bowl", "veg", True, [""]),
    ]
    for dish in bad_dishes:
        res = check_dish(dish, SafetyConstraints("veg", ("peanut",)))
        assert res.ok is False
        assert res.violations[0].code == "ALLERGEN_DATA_UNKNOWN"

    # When user has no allergies, empty/unknown allergen metadata does not block diet-safe dish.
    assert check_dish(bad_dishes[0], SafetyConstraints("veg", ())).ok is True


def test_fish_fry_name_inference_blocks_fish_allergy() -> None:
    fish_fry = DishSafetyInput("D0352", "Fish Fry", "nonveg", False, [])
    res = check_dish(fish_fry, SafetyConstraints("nonveg", ("fish",)))
    assert res.ok is False
    assert res.violations[0].code == "ALLERGEN_BLOCKED"
    assert res.violations[0].reason == "contains_fish"


def test_unknown_veg_type_fails_closed() -> None:
    dish = DishSafetyInput("D9", "Weird Item", "mystery", False, [])
    res = check_dish(dish, SafetyConstraints("nonveg"))
    assert res.ok is False
    assert res.violations[0].code == "DIET_BLOCKED"


def test_token_hashing_and_verification() -> None:
    raw = generate_raw_token()
    assert len(raw) >= 32
    digest = hash_token(raw, pepper="secret-pepper")
    assert digest != raw
    assert verify_token_hash(raw, digest, pepper="secret-pepper") is True
    assert verify_token_hash(raw, digest, pepper="wrong-pepper") is False
    assert verify_token_hash(raw + "x", digest, pepper="secret-pepper") is False


@given(
    veg_type=st.sampled_from(["veg", "egg", "nonveg"]),
    jain=st.booleans(),
    allergens=st.lists(
        st.sampled_from(["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"]),
        max_size=3,
    ),
)
def test_check_dish_diet_invariants(veg_type: str, jain: bool, allergens: list[str]) -> None:
    dish = DishSafetyInput("DX", "Generic Dish", veg_type, jain, allergens)
    if check_dish(dish, SafetyConstraints("veg")).ok:
        assert veg_type == "veg"
        assert "egg" not in allergens
    if check_dish(dish, SafetyConstraints("jain")).ok:
        assert veg_type == "veg"
        assert jain is True
        assert "egg" not in allergens
    if check_dish(dish, SafetyConstraints("eggetarian")).ok:
        assert veg_type in ("veg", "egg")
    assert check_dish(dish, SafetyConstraints("nonveg")).ok is True
