"""Pure structured constraint extraction and session tightening (GUIDE §6, §10, no I/O)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from backend.app.core.safety import (
    ALLERGEN_SYNONYMS,
    DIET_STRICTNESS,
    Diet,
    SafetyConstraints,
    normalize_allergen,
    normalize_allergens,
)
from backend.app.core.security import normalize_unicode_text

_CUISINE_ALIASES: tuple[tuple[str, str], ...] = (
    ("south indian", "South Indian"),
    ("north indian", "North Indian"),
    ("street food", "Street Food"),
    ("chaat", "Street Food"),
    ("biryanis", "Biryani"),
    ("biryani", "Biryani"),
    ("chinese", "Chinese"),
    ("indo-chinese", "Chinese"),
    ("desserts", "Desserts"),
    ("dessert", "Desserts"),
    ("mithai", "Desserts"),
    ("healthy", "Healthy"),
    ("salad", "Healthy"),
    ("salads", "Healthy"),
    ("seafood", "Seafood"),
)

_CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
}

_WORD_NUMBERS: dict[str, int] = {
    "one": 1,
    "single": 1,
    "two": 2,
    "couple": 2,
    "pair": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "dozen": 12,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "paanch": 5,
}

_PER_DISH_CUE_RE = re.compile(
    r"\b(?:each|per\s+(?:dish|item|plate|bowl|serving|person)|a\s+(?:dish|plate|bowl)|apiece)\b|/\s*(?:dish|item|plate)\b",
    re.IGNORECASE,
)
_ORDER_TOTAL_CUE_RE = re.compile(
    r"\b(?:total|in\s+total|altogether|combined|for\s+all|whole\s+order|entire\s+order|order\s+(?:under|below|within|budget))\b",
    re.IGNORECASE,
)

_ETA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:arrives?\s+in|within|under|below|less\s+than|max|in|<=)\s*(\d{1,3})\s*(?:minutes?|mins?|m)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d{1,3})\s*(?:minutes?|mins?|min)\s*(?:ke\s+andar|mein|me|or\s+less|max|delivery|eta)?\b",
        re.I,
    ),
)

_MAX_PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:under|below|less\s+than|within|upto|up\s+to|max(?:imum)?|at\s+most|not\s+more\s+than|<=)\s*(?:₹|rs\.?|inr)?\s*(\d{2,6})\b(?!\s*(?:minutes?|mins?|hr|hrs|hours?|km)\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:₹|rs\.?|inr)?\s*(\d{2,6})\s*(?:rupees?|rs\.?|rupaye)?\s*(?:ke\s+andar|se\s+kam|tak)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bbudget\s*(?:of|is|:)?\s*(?:₹|rs\.?|inr)?\s*(\d{2,6})\b(?!\s*(?:minutes?|mins?|hr|hrs|hours?|km)\b)",
        re.IGNORECASE,
    ),
    re.compile(r"(?:₹|rs\.?|inr)\s*(\d{2,6})\s*(?:max|or\s+less|budget|limit)\b", re.IGNORECASE),
)

_MIN_PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:above|over|more\s+than|at\s+least|min(?:imum)?|>=)\s*(?:₹|rs\.?|inr)?\s*(\d{2,6})\b(?!\s*(?:minutes?|mins?|hr|hrs|hours?|km)\b)",
        re.IGNORECASE,
    ),
)

_RANGE_PRICE_RE = re.compile(
    r"(?:\bbetween\s+(?:₹|rs\.?|inr)?\s*(\d{2,6})\s+(?:and|to|-)\s+(?:₹|rs\.?|inr)?\s*(\d{2,6})\b|\b(?:₹|rs\.?|inr)\s*(\d{2,6})\s*(?:-|to)\s*(?:₹|rs\.?|inr)?\s*(\d{2,6})\b)",
    re.IGNORECASE,
)

_EXCLUSION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:no|without|exclude|excluding|avoid|skip|hold\s+the|bina|bagair)\s+([a-z][a-z_\s\-]{1,28}?)(?=\s*(?:,|and\b|aur\b|or\b|that\b|under\b|below\b|within\b|in\b|for\b|ke\b|ka\b|ki\b|wala\b|chahiye\b|\bi\b|\bi'm\b|with\b|$|\.|!|\?))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([a-z][a-z_\-]{1,24})\s+(?:bilkul\s+)?(?:nahi|mat|nahi\s+chahiye|mat\s+dalna)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:allergic\s+to|allergy\s+to|intolerant\s+to)\s+([a-z][a-z_\s\-]{1,28}?)(?=\s*(?:,|and\b|aur\b|or\b|that\b|under\b|below\b|within\b|in\b|for\b|\bi\b|\bi'm\b|$|\.|!|\?))",
        re.IGNORECASE,
    ),
    re.compile(r"\b([a-z]+)[-\s]free\b", re.IGNORECASE),
)

_NON_EXCLUSION_NO_TERMS: frozenset[str] = frozenset(
    {
        "hurry",
        "rush",
        "limit",
        "budget",
        "preference",
        "preferences",
        "spice",
        "onion_garlic",
        "worries",
        "problem",
        "issue",
    }
)

_QTY_DIGIT_RE = re.compile(
    r"\b(?:order|get|want|add|send|make\s+it|x)\s+(\d{1,2})\s+(?!minutes?\b|mins?\b|rupees?\b|rs\b|inr\b)([a-z][a-z\s]{1,30}?)\b",
    re.IGNORECASE,
)
_QTY_PLATES_RE = re.compile(
    r"\b(\d{1,2})\s+(?:plates?|bowls?|orders?|servings?|boxes?|pieces?|pcs)\b",
    re.IGNORECASE,
)
_QTY_WORD_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|dozen|ek|do|teen|char|paanch|a\s+couple\s+of|couple\s+of)\s+(?!minutes?\b|mins?\b|hours?\b|rupees?\b|ke\b)([a-z]{3,20})\b",
    re.IGNORECASE,
)
_QTY_SHORT_RE = re.compile(
    r"^\s*(?:make\s+it\s+|yes\s*,?\s*make\s+it\s+|haan\s*,?\s*(?:lekin|par)\s+)?(\d{1,2}|two|three|four|five|ek|do|teen|char|paanch)(?:\s+kar\s+do)?\s*$",
    re.I,
)

_DISH_CANDIDATES_RE = re.compile(
    r"\b((?:veg|paneer|chicken|mutton|egg|prawn|fish|masala|butter|palak|dal|chana|aloo|gobi|mushroom|schezwan|hakka|tandoori|hyderabadi|malabar|fried|steamed)\s+(?:fried\s+rice|biryanis?|dosas?|idlis?|vadas?|curries|curry|pulao|noodles|rice|manchurian|momos|rolls?|kathi\s+rolls?|parathas?|naans?|rotis?|thalis?|salads?|chaat|samosas?|halwa|khichdi)|biryanis?|dosas?|idlis?|vadas?|uttapam|thalis?|curries|curry|pulao|noodles|manchurian|momos|kathi\s+rolls?|rolls?|chaat|samosas?|pav\s+bhaji|gulab\s+jamun|halwa|brownies?|salads?|khichdi|parathas?|naans?|rotis?)\b",
    re.IGNORECASE,
)

_DISH_PLURAL_NORMALIZATION: dict[str, str] = {
    "biryanis": "biryani",
    "dosas": "dosa",
    "idlis": "idli",
    "vadas": "vada",
    "thalis": "thali",
    "curries": "curry",
    "rolls": "roll",
    "samosas": "samosa",
    "brownies": "brownie",
    "salads": "salad",
    "parathas": "paratha",
    "naans": "naan",
    "rotis": "roti",
}

_COMMON_NON_DISH_WORDS: frozenset[str] = frozenset(
    {
        "something",
        "anything",
        "food",
        "dish",
        "dishes",
        "item",
        "items",
        "meal",
        "lunch",
        "dinner",
        "breakfast",
        "minutes",
        "minute",
        "min",
        "mins",
        "rupees",
        "rs",
    }
)


@dataclass(frozen=True)
class ExtractedConstraints:
    max_price_rupees: int | None = None
    min_price_rupees: int | None = None
    budget_scope: str = "order"  # "order" | "per_dish"
    per_dish_max_rupees: int | None = None
    order_max_rupees: int | None = None
    max_eta_minutes: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    spice_preference: str | None = None
    diet: Diet | None = None
    cuisine: str | None = None
    city: str | None = None
    quantity: int | None = None
    excluded_allergens: tuple[str, ...] = ()
    excluded_keywords: tuple[str, ...] = ()
    dish_query: str | None = None

    def to_summary_dict(self) -> dict[str, object]:
        out: dict[str, object] = {}
        if self.diet is not None:
            out["diet"] = self.diet
        if self.excluded_allergens:
            out["excluded_allergens"] = list(self.excluded_allergens)
        if self.excluded_keywords:
            out["excluded_keywords"] = list(self.excluded_keywords)
        if self.max_price_rupees is not None:
            out["max_price_rupees"] = self.max_price_rupees
            out["budget_scope"] = self.budget_scope
            out["per_dish_max_rupees"] = self.per_dish_max_rupees
            out["order_max_rupees"] = self.order_max_rupees
        if self.min_price_rupees is not None:
            out["min_price_rupees"] = self.min_price_rupees
        if self.max_eta_minutes is not None:
            out["max_eta_minutes"] = self.max_eta_minutes
        if self.min_spice is not None:
            out["min_spice"] = self.min_spice
        if self.max_spice is not None:
            out["max_spice"] = self.max_spice
        if self.spice_preference is not None:
            out["spice_preference"] = self.spice_preference
        if self.cuisine is not None:
            out["cuisine"] = self.cuisine
        if self.city is not None:
            out["city"] = self.city
        if self.quantity is not None:
            out["quantity"] = self.quantity
        if self.dish_query is not None:
            out["dish_query"] = self.dish_query
        return out


@dataclass(frozen=True)
class TightenedSessionState:
    diet: Diet
    allergens: tuple[str, ...]
    excluded_keywords: tuple[str, ...]
    request_budget_paise: int | None


def _extract_eta(text: str) -> int | None:
    lowered = text.lower()
    if re.search(
        r"\b(?:under|within|in)\s+(?:half\s+an\s+hour|half\s+hour|30\s*min)\b|"
        r"\baadhe\s+ghante\s*(?:ke\s+andar|mein|me)?\b",
        lowered,
    ):
        return 30
    if re.search(r"\b(?:under|within|in)\s+(?:an\s+hour|1\s*hour|one\s+hour)\b", lowered):
        return 60
    for pattern in _ETA_PATTERNS:
        m = pattern.search(text)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 240:
                return val
    return None


def _extract_prices(text: str) -> tuple[int | None, int | None]:
    # Strip ETA phrases first so "under 30 minutes" is never mistaken for price.
    cleaned = re.sub(r"\b\d{1,3}\s*(?:minutes?|mins?|hours?|hrs?)\b", " ", text, flags=re.I)
    min_p: int | None = None
    max_p: int | None = None

    range_m = _RANGE_PRICE_RE.search(cleaned)
    if range_m:
        g1, g2, g3, g4 = range_m.groups()
        lo = int(g1 or g3)
        hi = int(g2 or g4)
        min_p, max_p = min(lo, hi), max(lo, hi)

    if max_p is None:
        for pat in _MAX_PRICE_PATTERNS:
            m = pat.search(cleaned)
            if m:
                max_p = int(m.group(1))
                break

    if min_p is None:
        for pat in _MIN_PRICE_PATTERNS:
            m = pat.search(cleaned)
            if m:
                min_p = int(m.group(1))
                break

    return min_p, max_p


def _extract_spice(text: str) -> tuple[int | None, int | None, str | None]:
    lowered = text.lower()
    if re.search(r"\b(?:extra\s+spicy|very\s+spicy|super\s+spicy|fiery|zyada\s+teekha)\b", lowered):
        return 4, None, "extra_spicy"
    if re.search(
        r"\b(?:not\s+spicy|no\s+spice|non[-\s]?spicy|mild(?:ly)?|less\s+spicy|light|"
        r"kam\s+teekha|teekha\s+kam|bilkul\s+teekha\s+nahi|bina\s+mirch)\b",
        lowered,
    ):
        return None, 2, "mild"
    if re.search(r"\b(?:medium\s+spic(?:e|y)|moderately\s+spicy)\b", lowered):
        return 2, 3, "medium"
    if re.search(r"\b(?:spicy|hot|teekha|chatpata)\b", lowered):
        return 3, None, "spicy"
    return None, None, None


def _extract_diet(text: str) -> Diet | None:
    lowered = text.lower()
    if re.search(r"\bjain\b", lowered) or re.search(
        r"\bno\s+onion\s+(?:and\s+|or\s+)?no\s+garlic\b|\bbina\s+pyaaz\s+lehsun\b", lowered
    ):
        return "jain"
    if re.search(r"\b(?:non[-\s]?veg(?:etarian)?)\b", lowered):
        return "nonveg"
    if re.search(r"\beggetarian\b", lowered):
        return "eggetarian"
    if re.search(r"\b(?:pure\s+veg|vegetarian|veg|shudh\s+shakahari|shakahari)\b", lowered):
        return "veg"
    return None


def _extract_quantity(text: str) -> int | None:
    short_m = _QTY_SHORT_RE.match(text)
    if short_m:
        raw = short_m.group(1).lower()
        val = int(raw) if raw.isdigit() else _WORD_NUMBERS.get(raw, 1)
        return max(1, min(val, 50))

    # Strip price/ETA numbers before scanning generic quantities.
    cleaned = re.sub(r"(?:₹|rs\.?|inr)\s*\d+", " ", text, flags=re.I)
    cleaned = re.sub(
        r"\b(?:under|below|above|over|within|budget|max|min)\s+\d+\b", " ", cleaned, flags=re.I
    )
    cleaned = re.sub(r"\b\d+\s*(?:minutes?|mins?|hours?|hrs?)\b", " ", cleaned, flags=re.I)

    for pat in (_QTY_PLATES_RE, _QTY_DIGIT_RE):
        m = pat.search(cleaned)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 50:
                return val

    word_m = _QTY_WORD_RE.search(cleaned)
    if word_m:
        raw_word = word_m.group(1).lower().strip()
        target_word = word_m.group(2).lower().strip()
        if "couple" in raw_word:
            return 2
        if target_word not in _COMMON_NON_DISH_WORDS and raw_word in _WORD_NUMBERS:
            return _WORD_NUMBERS[raw_word]

    for_m = re.search(
        r"\bfor\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b(?!\s*(?:minutes?|mins?|hours?|hrs?|rupees?|rs)\b)",
        cleaned,
        re.IGNORECASE,
    )
    if for_m:
        tok = for_m.group(1).lower()
        val = int(tok) if tok.isdigit() else _WORD_NUMBERS.get(tok)
        if val is not None and 1 <= val <= 50:
            return val

    return None


def _extract_exclusions(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    allergens: set[str] = set()
    keywords: set[str] = set()

    for pat in _EXCLUSION_PATTERNS:
        for m in pat.finditer(text):
            raw_phrase = m.group(1).strip().lower()
            # Split compound exclusions like "peanuts or dairy" / "onion and garlic"
            parts = re.split(r"\s*(?:,|/|\band\b|\bor\b)\s*", raw_phrase)
            for part in parts:
                token = re.sub(r"^(?:any|the|extra|added)\s+", "", part.strip())
                if not token or token in ("spice", "spicy", "meat", "nonveg", "non-veg"):
                    continue
                norm_key = re.sub(r"[\s\-]+", "_", token)
                if norm_key in _NON_EXCLUSION_NO_TERMS:
                    continue
                canonical = normalize_allergen(token)
                if canonical in ALLERGEN_SYNONYMS.values() or norm_key in ALLERGEN_SYNONYMS:
                    allergens.add(canonical)
                elif len(token) >= 2:
                    keywords.add(token)

    return tuple(sorted(allergens)), tuple(sorted(keywords))


def _extract_cuisine_and_city(text: str) -> tuple[str | None, str | None]:
    # Ignore negated parts when detecting cuisine.
    positive_text = re.sub(
        r"\b(?:no|without|avoid|exclude|allergic\s+to)\s+[a-z\s,]+",
        " ",
        text,
        flags=re.IGNORECASE,
    ).lower()

    cuisine: str | None = None
    for alias, canonical in _CUISINE_ALIASES:
        if re.search(rf"\b{re.escape(alias)}\b", positive_text):
            cuisine = canonical
            break

    city: str | None = None
    lowered = text.lower()
    for alias, canonical in _CITY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lowered):
            city = canonical
            break

    return cuisine, city


def _extract_dish_query(text: str) -> str | None:
    positive_text = re.sub(
        r"\b(?:no|without|avoid|exclude|allergic\s+to)\s+[a-z\s,]+",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    m = _DISH_CANDIDATES_RE.search(positive_text)
    if not m:
        return None
    words = [_DISH_PLURAL_NORMALIZATION.get(w, w) for w in m.group(1).strip().lower().split()]
    candidate = " ".join(words)
    if candidate in _COMMON_NON_DISH_WORDS:
        return None
    return candidate


def _decide_budget_scope(
    text: str, *, max_price_rupees: int | None, quantity: int | None
) -> tuple[str, int | None, int | None]:
    if max_price_rupees is None:
        return "order", None, None

    qty = quantity if quantity and quantity >= 1 else 1
    if _PER_DISH_CUE_RE.search(text):
        return "per_dish", max_price_rupees, max_price_rupees * qty

    if _ORDER_TOTAL_CUE_RE.search(text) or qty > 1:
        return "order", max_price_rupees // qty, max_price_rupees

    return "order", max_price_rupees, max_price_rupees


def extract_constraints(text: str) -> ExtractedConstraints:
    """Extract structured food-ordering constraints from a natural-language user message."""
    stripped = normalize_unicode_text(text).strip()
    if not stripped:
        return ExtractedConstraints()

    eta = _extract_eta(stripped)
    min_price, max_price = _extract_prices(stripped)
    min_spice, max_spice, spice_pref = _extract_spice(stripped)
    diet = _extract_diet(stripped)
    quantity = _extract_quantity(stripped)
    excluded_allergens, excluded_keywords = _extract_exclusions(stripped)
    cuisine, city = _extract_cuisine_and_city(stripped)
    dish_query = _extract_dish_query(stripped)
    scope, per_dish_max, order_max = _decide_budget_scope(
        stripped, max_price_rupees=max_price, quantity=quantity
    )

    return ExtractedConstraints(
        max_price_rupees=max_price,
        min_price_rupees=min_price,
        budget_scope=scope,
        per_dish_max_rupees=per_dish_max,
        order_max_rupees=order_max,
        max_eta_minutes=eta,
        min_spice=min_spice,
        max_spice=max_spice,
        spice_preference=spice_pref,
        diet=diet,
        cuisine=cuisine,
        city=city,
        quantity=quantity,
        excluded_allergens=excluded_allergens,
        excluded_keywords=excluded_keywords,
        dish_query=dish_query,
    )


def tighten_session_constraints(
    *,
    profile: SafetyConstraints,
    previous_diet: Diet | None = None,
    previous_allergens: Sequence[str] = (),
    previous_excluded_keywords: Sequence[str] = (),
    previous_budget_paise: int | None = None,
    extracted: ExtractedConstraints,
) -> TightenedSessionState:
    """Persist and tighten session diet/allergens/exclusions/budget across turns (never loosen)."""
    current_diet: Diet = profile.diet
    for candidate in (previous_diet, extracted.diet):
        if candidate is not None and DIET_STRICTNESS.get(candidate, -1) > DIET_STRICTNESS.get(
            current_diet, 3
        ):
            current_diet = candidate

    merged_allergens = normalize_allergens(
        [*profile.allergens, *previous_allergens, *extracted.excluded_allergens]
    )
    merged_keywords = tuple(
        sorted(
            {
                kw.strip().lower()
                for kw in (*previous_excluded_keywords, *extracted.excluded_keywords)
                if kw.strip()
            }
        )
    )

    budget_paise = previous_budget_paise
    if extracted.order_max_rupees is not None:
        new_cap = extracted.order_max_rupees * 100
        budget_paise = new_cap if budget_paise is None else min(budget_paise, new_cap)

    return TightenedSessionState(
        diet=current_diet,
        allergens=merged_allergens,
        excluded_keywords=merged_keywords,
        request_budget_paise=budget_paise,
    )
