"""Pure safety engine for diet, allergen, budget, and high-value enforcement (GUIDE §6, no I/O)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from backend.app.core.security import normalize_unicode_text

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
VALID_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})
VALID_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})

# Higher rank = stricter diet. Session constraints may only move UP this lattice, never down.
DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

DEFAULT_HIGH_VALUE_THRESHOLD_PAISE = 200_000

ALLERGEN_SYNONYMS: dict[str, str] = {
    # peanut
    "peanut": "peanut",
    "peanuts": "peanut",
    "peanut_butter": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "mungfali": "peanut",
    "moongfali": "peanut",
    "singdana": "peanut",
    "shengdana": "peanut",
    # dairy
    "dairy": "dairy",
    "milk": "dairy",
    "doodh": "dairy",
    "lactose": "dairy",
    "whey": "dairy",
    "paneer": "dairy",
    "chhena": "dairy",
    "chenna": "dairy",
    "curd": "dairy",
    "dahi": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "makkhan": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "malai": "dairy",
    # gluten
    "gluten": "gluten",
    "wheat": "gluten",
    "gehu": "gluten",
    "maida": "gluten",
    "atta": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "roti": "gluten",
    "naan": "gluten",
    "sooji": "gluten",
    "rava": "gluten",
    # soy
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "soyabean": "soy",
    "soy_sauce": "soy",
    "tofu": "soy",
    "edamame": "soy",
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
    "ande": "egg",
    "egg_white": "egg",
    "egg_yolk": "egg",
    "omelette": "egg",
    "omelet": "egg",
    # shellfish
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "jhinga": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "mussel": "shellfish",
    "squid": "shellfish",
    "clam": "shellfish",
    # fish
    "fish": "fish",
    "machli": "fish",
    "machhli": "fish",
    "salmon": "fish",
    "tuna": "fish",
}

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "fish",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)

# Supplemental high-precision name checks for allergens occasionally omitted in source data
# (e.g., 93 Fish Fry dishes in twiggy_genie_v1 have allergens=[]).
_NAME_ALLERGEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fish", re.compile(r"\b(fish|salmon|tuna|machli|machhli)\b", re.IGNORECASE)),
    (
        "shellfish",
        re.compile(
            r"\b(prawn|prawns|jhinga|shrimp|crab|lobster|mussel|squid|clam)\b", re.IGNORECASE
        ),
    ),
    (
        "peanut",
        re.compile(r"\b(peanut|peanuts|groundnut|mungfali|moongfali|singdana|shengdana)\b", re.I),
    ),
    ("egg", re.compile(r"\b(egg|eggs|anda|ande|omelette|omelet|bhurji)\b", re.IGNORECASE)),
    (
        "dairy",
        re.compile(
            r"\b(paneer|cheese|butter|makkhan|ghee|malai|cream|lassi|curd|dahi|kheer|rabri|raita|milk|doodh|chhena|chenna)\b",
            re.IGNORECASE,
        ),
    ),
    ("soy", re.compile(r"\b(soy|soya|soybean|soyabean|tofu|edamame)\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class SafetyConstraints:
    diet: Diet = "veg"
    allergens: tuple[str, ...] = ()
    default_budget_paise: int | None = None
    request_budget_paise: int | None = None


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


@dataclass(frozen=True)
class FinancialCheckResult:
    ok: bool
    requires_high_value_confirm: bool
    exceeds_default_budget: bool
    exceeds_request_budget: bool
    warnings: tuple[str, ...]
    violations: tuple[Violation, ...]


def normalize_allergen(raw: str) -> str:
    """Normalize an allergen string (NFKC + zero-width strip) and collapse known synonyms."""
    cleaned = normalize_unicode_text(raw).strip().lower()
    key = re.sub(r"[\s\-]+", "_", cleaned)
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


def merge_constraints(
    profile: SafetyConstraints,
    *,
    session_diet: Diet | None = None,
    session_allergens: Sequence[str] = (),
    session_request_budget_paise: int | None = None,
) -> SafetyConstraints:
    """Combine profile and session constraints. Session text can ONLY tighten safety, never loosen."""
    effective_diet: Diet = profile.diet
    if session_diet is not None:
        prof_rank = DIET_STRICTNESS.get(profile.diet, 3)
        sess_rank = DIET_STRICTNESS.get(session_diet, -1)
        if sess_rank > prof_rank:
            effective_diet = session_diet

    combined_allergens = normalize_allergens([*profile.allergens, *session_allergens])

    effective_request_budget = profile.request_budget_paise
    if session_request_budget_paise is not None:
        if effective_request_budget is None:
            effective_request_budget = session_request_budget_paise
        else:
            effective_request_budget = min(effective_request_budget, session_request_budget_paise)

    return SafetyConstraints(
        diet=effective_diet,
        allergens=combined_allergens,
        default_budget_paise=profile.default_budget_paise,
        request_budget_paise=effective_request_budget,
    )


def evaluate_order_financials(
    total_paise: int,
    *,
    default_budget_paise: int | None = None,
    request_budget_paise: int | None = None,
    high_value_threshold_paise: int = DEFAULT_HIGH_VALUE_THRESHOLD_PAISE,
) -> FinancialCheckResult:
    """Apply high-value (> ₹2,000), default budget (warn), and request budget (hard limit) rules."""
    requires_hv = total_paise > high_value_threshold_paise
    exceeds_default = default_budget_paise is not None and total_paise > default_budget_paise
    exceeds_request = request_budget_paise is not None and total_paise > request_budget_paise

    warnings: list[str] = []
    violations: list[Violation] = []

    if exceeds_default and default_budget_paise is not None:
        warnings.append(
            f"Order total ₹{total_paise / 100:.2f} exceeds your default budget of ₹{default_budget_paise / 100:.2f}."
        )
    if requires_hv:
        warnings.append(
            f"High-value order (over ₹{high_value_threshold_paise / 100:.0f}): "
            "placing this order requires confirm_high_value=true."
        )
    if exceeds_request and request_budget_paise is not None:
        violations.append(
            Violation(
                code="BUDGET_EXCEEDED",
                reason="exceeds_request_budget",
                detail=(
                    f"Order total ₹{total_paise / 100:.2f} exceeds your stated limit "
                    f"of ₹{request_budget_paise / 100:.2f}."
                ),
            )
        )

    return FinancialCheckResult(
        ok=not violations,
        requires_high_value_confirm=requires_hv,
        exceeds_default_budget=exceeds_default,
        exceeds_request_budget=exceeds_request,
        warnings=tuple(warnings),
        violations=tuple(violations),
    )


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


def inferred_allergens_from_name(name: str) -> set[str]:
    """Return high-precision canonical allergens inferred from dish name."""
    norm_name = normalize_unicode_text(name)
    inferred: set[str] = set()
    for canonical, pattern in _NAME_ALLERGEN_PATTERNS:
        if pattern.search(norm_name):
            inferred.add(canonical)
    return inferred


def check_dish(dish: DishSafetyInput, constraints: SafetyConstraints) -> SafetyResult:
    """Pure safety check for diet and allergen rules (fails closed on missing/bad data)."""
    violations: list[Violation] = []
    blocked_allergens = {normalize_allergen(a) for a in constraints.allergens}
    parse_ok, declared_allergens = _parse_dish_allergens(dish.allergens)
    name_allergens = inferred_allergens_from_name(dish.name)
    effective_allergens = declared_allergens | name_allergens

    # Diet checks (check both veg_type and egg allergen/name: Chicken Kathi Roll is nonveg+egg).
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
        if veg_type != "veg" or dish.jain_friendly is not True or "egg" in effective_allergens:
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
