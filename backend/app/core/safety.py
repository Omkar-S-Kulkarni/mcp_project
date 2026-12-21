"""Pure safety engine for diet and allergen enforcement (GUIDE §6, no I/O)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
VALID_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})
VALID_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})

ALLERGEN_SYNONYMS: dict[str, str] = {
    # peanut
    "peanut": "peanut",
    "peanuts": "peanut",
    "peanut_butter": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "mungfali": "peanut",
    "moongfali": "peanut",
    # dairy
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "whey": "dairy",
    "paneer": "dairy",
    "curd": "dairy",
    "dahi": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "malai": "dairy",
    # gluten
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "atta": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "roti": "gluten",
    "naan": "gluten",
    # soy
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "soy_sauce": "soy",
    "tofu": "soy",
    # tree_nut
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "kaju": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "badam": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "akhrot": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "pista": "tree_nut",
    # egg
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "egg_white": "egg",
    "egg_yolk": "egg",
    "omelette": "egg",
    "omelet": "egg",
    # shellfish
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "mussel": "shellfish",
    "squid": "shellfish",
    "clam": "shellfish",
    # fish
    "fish": "fish",
    "machli": "fish",
    "salmon": "fish",
    "tuna": "fish",
}

# Supplemental high-precision name checks for allergens occasionally omitted in source data
# (e.g., 93 Fish Fry dishes in twiggy_genie_v1 have allergens=[]).
_NAME_ALLERGEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fish", re.compile(r"\b(fish|salmon|tuna|machli)\b", re.IGNORECASE)),
    (
        "shellfish",
        re.compile(r"\b(prawn|prawns|shrimp|crab|lobster|mussel|squid|clam)\b", re.IGNORECASE),
    ),
    ("peanut", re.compile(r"\b(peanut|groundnut|mungfali|moongfali)\b", re.IGNORECASE)),
    ("egg", re.compile(r"\b(egg|anda|omelette|omelet|bhurji)\b", re.IGNORECASE)),
    (
        "dairy",
        re.compile(
            r"\b(paneer|cheese|butter|ghee|malai|cream|lassi|curd|dahi|kheer|rabri|raita|milk)\b",
            re.IGNORECASE,
        ),
    ),
    ("soy", re.compile(r"\b(soy|soya|tofu)\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class SafetyConstraints:
    diet: Diet = "veg"
    allergens: tuple[str, ...] = ()


@dataclass(frozen=True)
class DishSafetyInput:
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: Any


@dataclass(frozen=True)
class Violation:
    code: str
    reason: str
    detail: str


@dataclass(frozen=True)
class SafetyResult:
    ok: bool
    violations: tuple[Violation, ...]


def normalize_allergen(raw: str) -> str:
    """Normalize an allergen string and collapse known synonyms."""
    key = re.sub(r"[\s\-]+", "_", raw.strip().lower())
    return ALLERGEN_SYNONYMS.get(key, key)


def normalize_allergens(items: Sequence[str]) -> tuple[str, ...]:
    """Return a sorted, deduplicated tuple of canonical allergen names."""
    normalized: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        cleaned = normalize_allergen(item)
        if cleaned:
            normalized.add(cleaned)
    return tuple(sorted(normalized))


def _parse_dish_allergens(raw: Any) -> tuple[bool, set[str]]:
    """Parse dish allergens; returns (parse_ok, canonical_set). Fails closed on bad data."""
    if not isinstance(raw, list | tuple | set):
        return False, set()
    parsed: set[str] = set()
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            return False, set()
        parsed.add(normalize_allergen(entry))
    return True, parsed


def _inferred_allergens_from_name(name: str) -> set[str]:
    inferred: set[str] = set()
    for canonical, pattern in _NAME_ALLERGEN_PATTERNS:
        if pattern.search(name):
            inferred.add(canonical)
    return inferred


def check_dish(dish: DishSafetyInput, constraints: SafetyConstraints) -> SafetyResult:
    """Pure safety check for diet and allergen rules (fails closed on missing/bad data)."""
    violations: list[Violation] = []
    blocked_allergens = {normalize_allergen(a) for a in constraints.allergens}
    parse_ok, declared_allergens = _parse_dish_allergens(dish.allergens)
    name_allergens = _inferred_allergens_from_name(dish.name)
    effective_allergens = declared_allergens | name_allergens

    # Diet checks (use both veg_type and egg allergen/name because e.g. Chicken Kathi Roll is nonveg+egg).
    veg_type = dish.veg_type.strip().lower() if isinstance(dish.veg_type, str) else ""
    if veg_type not in VALID_VEG_TYPES:
        violations.append(
            Violation(
                code="DIET_BLOCKED",
                reason="unknown_veg_type",
                detail=f"Dish '{dish.name}' has unrecognized veg_type '{dish.veg_type}'.",
            )
        )
    elif constraints.diet == "veg":
        if veg_type != "veg":
            violations.append(
                Violation(
                    code="DIET_BLOCKED",
                    reason="not_vegetarian",
                    detail=f"Dish '{dish.name}' is marked '{veg_type}', which is not allowed for a veg diet.",
                )
            )
        elif "egg" in effective_allergens:
            violations.append(
                Violation(
                    code="DIET_BLOCKED",
                    reason="contains_egg",
                    detail=f"Dish '{dish.name}' contains egg, which is not allowed for a veg diet.",
                )
            )
    elif constraints.diet == "jain":
        if veg_type != "veg" or not dish.jain_friendly or "egg" in effective_allergens:
            violations.append(
                Violation(
                    code="DIET_BLOCKED",
                    reason="not_jain_friendly",
                    detail=f"Dish '{dish.name}' is not Jain-friendly.",
                )
            )
    elif constraints.diet == "eggetarian":
        if veg_type not in ("veg", "egg"):
            violations.append(
                Violation(
                    code="DIET_BLOCKED",
                    reason="contains_meat_or_seafood",
                    detail=f"Dish '{dish.name}' is '{veg_type}', which is not allowed for an eggetarian diet.",
                )
            )
    elif constraints.diet != "nonveg":
        violations.append(
            Violation(
                code="DIET_BLOCKED",
                reason="unknown_diet",
                detail=f"Unrecognized diet constraint '{constraints.diet}'.",
            )
        )

    # Allergen checks (fail closed if user has allergies and dish allergen data is missing/unparseable).
    if blocked_allergens:
        if not parse_ok:
            violations.append(
                Violation(
                    code="ALLERGEN_DATA_UNKNOWN",
                    reason="missing_or_unparseable_allergens",
                    detail=f"Allergen information for '{dish.name}' is missing or invalid; blocked for safety.",
                )
            )
        else:
            matched = sorted(effective_allergens & blocked_allergens)
            for allergen in matched:
                source = "declared allergens" if allergen in declared_allergens else "dish name"
                violations.append(
                    Violation(
                        code="ALLERGEN_BLOCKED",
                        reason=f"contains_{allergen}",
                        detail=f"Dish '{dish.name}' contains '{allergen}' ({source}), which you are allergic to.",
                    )
                )

    return SafetyResult(ok=not violations, violations=tuple(violations))


# Alias matching GUIDE §6 naming.
checkDish = check_dish
