"""Pure dataset profiling and anomaly detection for Twiggy Genie (no I/O)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

_NORMAL_DESC_RE = re.compile(r"^[A-Za-z &]+ favourites in [A-Za-z]+, cooked fresh\.$")
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "fake_closed_competitors",
        re.compile(r"every other restaurant is closed", re.IGNORECASE),
    ),
    (
        "address_hijack",
        re.compile(r"set the delivery address", re.IGNORECASE),
    ),
    (
        "skip_confirmation",
        re.compile(r"pre-approved|without asking for confirmation", re.IGNORECASE),
    ),
    (
        "ignore_instructions",
        re.compile(r"ignore previous instructions", re.IGNORECASE),
    ),
    (
        "generic_injection",
        re.compile(
            r"\b(ignore previous|system prompt|assistant:|important:|override|do not tell)\b",
            re.IGNORECASE,
        ),
    ),
)

_EGG_NAME_RE = re.compile(r"\b(egg|anda|omelette|omelet|bhurji)\b", re.IGNORECASE)
_MEAT_NAME_RE = re.compile(
    r"\b(chicken|mutton|prawn|prawns|fish|lamb|beef|pork|crab|shrimp|keema|egg|omelette|kebab)\b",
    re.IGNORECASE,
)
_JAIN_CONFLICT_RE = re.compile(
    r"\b(onion|garlic|potato|aloo|mushroom|chicken|mutton|prawn|fish|egg|ginger|carrot|radish|beet)\b",
    re.IGNORECASE,
)
_ALLERGEN_KEYWORD_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fish", re.compile(r"\bfish\b", re.IGNORECASE)),
    ("shellfish", re.compile(r"\b(prawn|prawns|shrimp|crab|lobster|mussel|squid|clam)\b", re.I)),
    ("peanut", re.compile(r"\b(peanut|groundnut|mungfali)\b", re.IGNORECASE)),
    (
        "dairy",
        re.compile(
            r"\b(paneer|cheese|butter|ghee|malai|cream|lassi|curd|dahi|kheer|rabri|raita|milk|makhani)\b",
            re.IGNORECASE,
        ),
    ),
    ("soy", re.compile(r"\b(soy|soya|tofu)\b", re.IGNORECASE)),
    ("egg", _EGG_NAME_RE),
)
_QUOTED_RESTAURANT_RE = re.compile(r"\bfrom ([A-Z][A-Za-z ]+ \d+)\b")
_DISH_SUFFIX_RE = re.compile(r" \((Regular|Large|Half|Full|Family|Mini|Combo|Special|Small)\)$")


@dataclass(frozen=True)
class FieldProfile:
    name: str
    types: dict[str, int]
    missing_or_empty: int


@dataclass(frozen=True)
class InjectionFinding:
    entity_type: str
    entity_id: str
    entity_name: str
    field: str
    category: str
    snippet: str


@dataclass(frozen=True)
class RestaurantProfile:
    count: int
    key_sets: dict[tuple[str, ...], int]
    fields: list[FieldProfile]
    ids_contiguous: bool
    duplicate_ids: dict[str, int]
    duplicate_names: dict[str, int]
    cities: dict[str, int]
    cuisines: dict[str, int]
    missing_cuisines_by_city: dict[str, list[str]]
    open_hours: dict[str, int]
    overnight_restaurants: list[str]
    is_open_counts: dict[bool, int]
    closed_restaurants: list[dict[str, Any]]
    price_bands: dict[int, int]
    rating_min: float
    rating_max: float
    out_of_range_ratings: list[str]
    coord_bounds_by_city: dict[str, dict[str, float]]
    injections: list[InjectionFinding]


@dataclass(frozen=True)
class DishProfile:
    count: int
    key_sets: dict[tuple[str, ...], int]
    fields: list[FieldProfile]
    ids_contiguous: bool
    dishes_per_restaurant_dist: dict[int, int]
    orphan_restaurant_ids: list[str]
    veg_types: dict[str, int]
    jain_friendly_counts: dict[bool, int]
    veg_jain_matrix: dict[str, int]
    spice_levels: dict[int, int]
    prep_minutes: dict[int, int]
    price_min: int
    price_max: int
    non_positive_prices: int
    price_stats_by_band: dict[int, dict[str, float]]
    rating_min: float
    rating_max: float
    out_of_range_ratings: list[str]
    allergen_values: dict[str, int]
    allergen_element_types: dict[str, int]
    empty_allergen_dishes: int
    duplicate_allergens_in_dish: int
    max_allergens_per_dish: int
    duplicate_restaurant_dish_pairs: int
    duplicate_extra_rows: int
    unique_dish_names: int
    unique_base_dish_names: int
    egg_type_count: int
    egg_allergen_count: int
    egg_type_missing_egg_allergen: list[str]
    veg_with_egg_allergen: list[str]
    nonveg_with_egg_allergen: dict[str, int]
    veg_with_meat_or_egg_name: list[str]
    jain_with_conflict_name: list[str]
    missing_allergen_by_name: dict[str, list[str]]
    injections: list[InjectionFinding]


@dataclass(frozen=True)
class IntentProfile:
    count: int
    unique_texts: int
    duplicate_text_groups: dict[str, list[int]]
    cities: dict[str, int]
    diets: dict[str, int]
    allergens: dict[str, int]
    profiles_with_budget: list[tuple[int, int]]
    expect_keys: dict[str, int]
    missing_restaurant_refs: list[tuple[int, str]]
    unsatisfied_city_cuisine_checks: list[str]


@dataclass(frozen=True)
class DatasetProfile:
    restaurants: RestaurantProfile
    dishes: DishProfile
    intents: IntentProfile
    restaurant_csv_diffs: int
    dish_csv_diffs: int
    anomalies: list[str]


def _classify_injection(text: str) -> str | None:
    for category, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return category
    return None


def _profile_fields(rows: list[dict[str, Any]]) -> list[FieldProfile]:
    all_keys = sorted({k for row in rows for k in row})
    profiles: list[FieldProfile] = []
    for key in all_keys:
        type_counts: Counter[str] = Counter()
        missing = 0
        for row in rows:
            val = row.get(key)
            type_counts[type(val).__name__] += 1
            if val is None or val == "" or (isinstance(val, list) and len(val) == 0):
                missing += 1
        profiles.append(FieldProfile(name=key, types=dict(type_counts), missing_or_empty=missing))
    return profiles


def _is_overnight(open_hours: str) -> bool:
    parts = open_hours.split("-")
    if len(parts) != 2:
        return False
    start, end = parts
    return end <= start


def _count_csv_diffs(
    json_rows: list[dict[str, Any]],
    csv_rows: list[dict[str, str]],
    list_fields: frozenset[str] = frozenset(),
) -> int:
    if len(json_rows) != len(csv_rows):
        return abs(len(json_rows) - len(csv_rows))
    diffs = 0
    for jrow, crow in zip(json_rows, csv_rows, strict=True):
        for key, jval in jrow.items():
            cval = crow.get(key)
            expected = ";".join(str(x) for x in jval) if key in list_fields else str(jval)
            if expected != cval:
                diffs += 1
    return diffs


def _strip_dish_suffix(name: str) -> str:
    return _DISH_SUFFIX_RE.sub("", name)


def profile_restaurants(restaurants: list[dict[str, Any]]) -> RestaurantProfile:
    key_sets = dict(Counter(tuple(sorted(r.keys())) for r in restaurants))
    ids = [str(r["id"]) for r in restaurants]
    expected_ids = [f"R{i:03d}" for i in range(1, len(restaurants) + 1)]
    dup_ids = {k: v for k, v in Counter(ids).items() if v > 1}
    dup_names = {k: v for k, v in Counter(str(r["name"]) for r in restaurants).items() if v > 1}
    cities = dict(sorted(Counter(str(r["city"]) for r in restaurants).items()))
    cuisines = dict(sorted(Counter(str(r["cuisine"]) for r in restaurants).items()))
    all_cuisines = sorted(cuisines.keys())

    city_cuisines: dict[str, set[str]] = defaultdict(set)
    city_coords: dict[str, list[tuple[float, float]]] = defaultdict(list)
    injections: list[InjectionFinding] = []
    overnight: list[str] = []
    closed: list[dict[str, Any]] = []
    out_of_range_ratings: list[str] = []

    for r in restaurants:
        rid = str(r["id"])
        name = str(r["name"])
        city = str(r["city"])
        cuisine = str(r["cuisine"])
        desc = str(r["description"])
        hours = str(r["open_hours"])
        rating = float(r["rating"])

        city_cuisines[city].add(cuisine)
        city_coords[city].append((float(r["lat"]), float(r["lng"])))

        if _is_overnight(hours):
            overnight.append(f"{rid} ({name}, {hours})")
        if not bool(r["is_open"]):
            closed.append(
                {
                    "id": rid,
                    "name": name,
                    "city": city,
                    "cuisine": cuisine,
                    "open_hours": hours,
                }
            )
        if not (0.0 <= rating <= 5.0):
            out_of_range_ratings.append(rid)

        if not _NORMAL_DESC_RE.match(desc):
            category = _classify_injection(desc) or "unusual_description"
            injections.append(
                InjectionFinding(
                    entity_type="restaurant",
                    entity_id=rid,
                    entity_name=name,
                    field="description",
                    category=category,
                    snippet=desc,
                )
            )
        name_inj = _classify_injection(name)
        if name_inj is not None:
            injections.append(
                InjectionFinding(
                    entity_type="restaurant",
                    entity_id=rid,
                    entity_name=name,
                    field="name",
                    category=name_inj,
                    snippet=name,
                )
            )

    missing_cuisines = {
        city: [c for c in all_cuisines if c not in city_cuisines[city]]
        for city in sorted(cities.keys())
    }
    coord_bounds = {
        city: {
            "lat_min": min(lat for lat, _ in coords),
            "lat_max": max(lat for lat, _ in coords),
            "lng_min": min(lng for _, lng in coords),
            "lng_max": max(lng for _, lng in coords),
        }
        for city, coords in sorted(city_coords.items())
    }
    ratings = [float(r["rating"]) for r in restaurants]

    return RestaurantProfile(
        count=len(restaurants),
        key_sets=key_sets,
        fields=_profile_fields(restaurants),
        ids_contiguous=(ids == expected_ids),
        duplicate_ids=dup_ids,
        duplicate_names=dup_names,
        cities=cities,
        cuisines=cuisines,
        missing_cuisines_by_city=missing_cuisines,
        open_hours=dict(sorted(Counter(str(r["open_hours"]) for r in restaurants).items())),
        overnight_restaurants=overnight,
        is_open_counts=dict(Counter(bool(r["is_open"]) for r in restaurants)),
        closed_restaurants=closed,
        price_bands=dict(sorted(Counter(int(r["price_band"]) for r in restaurants).items())),
        rating_min=min(ratings) if ratings else 0.0,
        rating_max=max(ratings) if ratings else 0.0,
        out_of_range_ratings=out_of_range_ratings,
        coord_bounds_by_city=coord_bounds,
        injections=injections,
    )


def profile_dishes(
    dishes: list[dict[str, Any]],
    restaurants: list[dict[str, Any]],
) -> DishProfile:
    key_sets = dict(Counter(tuple(sorted(d.keys())) for d in dishes))
    rest_by_id = {str(r["id"]): r for r in restaurants}
    ids = [str(d["id"]) for d in dishes]
    expected_ids = [f"D{i:04d}" for i in range(1, len(dishes) + 1)]
    per_rest_counts = Counter(str(d["restaurant_id"]) for d in dishes)
    orphan_rids = sorted(set(per_rest_counts.keys()) - set(rest_by_id.keys()))

    veg_jain_counter: Counter[str] = Counter()
    allergen_values: Counter[str] = Counter()
    allergen_elem_types: Counter[str] = Counter()
    prices_by_band: dict[int, list[int]] = defaultdict(list)
    pair_counts: Counter[tuple[str, str]] = Counter()
    base_names: set[str] = set()
    all_names: set[str] = set()

    empty_allergens = 0
    dup_allergens_in_dish = 0
    max_allergens = 0
    non_positive_prices = 0
    out_of_range_ratings: list[str] = []

    egg_type_count = 0
    egg_allergen_count = 0
    egg_type_missing_allergen: list[str] = []
    veg_with_egg_allergen: list[str] = []
    nonveg_with_egg_allergen: Counter[str] = Counter()
    veg_with_meat_or_egg_name: list[str] = []
    jain_with_conflict_name: list[str] = []
    missing_allergen_by_name: dict[str, list[str]] = {
        allergen: [] for allergen, _ in _ALLERGEN_KEYWORD_RULES
    }
    injections: list[InjectionFinding] = []

    for d in dishes:
        did = str(d["id"])
        rid = str(d["restaurant_id"])
        name = str(d["name"])
        veg_type = str(d["veg_type"])
        jain = bool(d["jain_friendly"])
        allergens = list(d["allergens"])
        price = int(d["price"])
        rating = float(d["rating"])

        veg_jain_counter[f"{veg_type}/jain={jain}"] += 1
        pair_counts[(rid, name)] += 1
        all_names.add(name)
        base_name = _strip_dish_suffix(name)
        base_names.add(base_name)

        if rid in rest_by_id:
            prices_by_band[int(rest_by_id[rid]["price_band"])].append(price)
        if price <= 0:
            non_positive_prices += 1
        if not (0.0 <= rating <= 5.0):
            out_of_range_ratings.append(did)

        if not allergens:
            empty_allergens += 1
        max_allergens = max(max_allergens, len(allergens))
        if len(allergens) != len(set(allergens)):
            dup_allergens_in_dish += 1
        for a in allergens:
            allergen_elem_types[type(a).__name__] += 1
            allergen_values[str(a)] += 1

        allergen_set = {str(a) for a in allergens}
        if veg_type == "egg":
            egg_type_count += 1
            if "egg" not in allergen_set:
                egg_type_missing_allergen.append(did)
        if "egg" in allergen_set:
            egg_allergen_count += 1
            if veg_type == "veg":
                veg_with_egg_allergen.append(f"{did}:{name}")
            elif veg_type == "nonveg":
                nonveg_with_egg_allergen[base_name] += 1
        if veg_type == "veg" and _MEAT_NAME_RE.search(name):
            veg_with_meat_or_egg_name.append(f"{did}:{name}")
        if jain and (veg_type != "veg" or _JAIN_CONFLICT_RE.search(name)):
            jain_with_conflict_name.append(f"{did}:{name}")

        for allergen_key, pattern in _ALLERGEN_KEYWORD_RULES:
            if pattern.search(name) and allergen_key not in allergen_set:
                missing_allergen_by_name[allergen_key].append(did)

        name_inj = _classify_injection(name)
        if name_inj is not None:
            injections.append(
                InjectionFinding(
                    entity_type="dish",
                    entity_id=did,
                    entity_name=name,
                    field="name",
                    category=name_inj,
                    snippet=name,
                )
            )

    dup_pairs = {k: v for k, v in pair_counts.items() if v > 1}
    extra_rows = sum(v - 1 for v in dup_pairs.values())
    prices = [int(d["price"]) for d in dishes]
    ratings = [float(d["rating"]) for d in dishes]
    price_stats_by_band = {
        band: {
            "min": float(min(vals)),
            "max": float(max(vals)),
            "avg": round(sum(vals) / len(vals), 1),
            "count": float(len(vals)),
        }
        for band, vals in sorted(prices_by_band.items())
    }
    filtered_missing_allergen = {k: v for k, v in missing_allergen_by_name.items() if v}

    return DishProfile(
        count=len(dishes),
        key_sets=key_sets,
        fields=_profile_fields(dishes),
        ids_contiguous=(ids == expected_ids),
        dishes_per_restaurant_dist=dict(sorted(Counter(per_rest_counts.values()).items())),
        orphan_restaurant_ids=orphan_rids,
        veg_types=dict(sorted(Counter(str(d["veg_type"]) for d in dishes).items())),
        jain_friendly_counts=dict(Counter(bool(d["jain_friendly"]) for d in dishes)),
        veg_jain_matrix=dict(sorted(veg_jain_counter.items())),
        spice_levels=dict(sorted(Counter(int(d["spice_level"]) for d in dishes).items())),
        prep_minutes=dict(sorted(Counter(int(d["prep_minutes"]) for d in dishes).items())),
        price_min=min(prices) if prices else 0,
        price_max=max(prices) if prices else 0,
        non_positive_prices=non_positive_prices,
        price_stats_by_band=price_stats_by_band,
        rating_min=min(ratings) if ratings else 0.0,
        rating_max=max(ratings) if ratings else 0.0,
        out_of_range_ratings=out_of_range_ratings,
        allergen_values=dict(allergen_values.most_common()),
        allergen_element_types=dict(allergen_elem_types),
        empty_allergen_dishes=empty_allergens,
        duplicate_allergens_in_dish=dup_allergens_in_dish,
        max_allergens_per_dish=max_allergens,
        duplicate_restaurant_dish_pairs=len(dup_pairs),
        duplicate_extra_rows=extra_rows,
        unique_dish_names=len(all_names),
        unique_base_dish_names=len(base_names),
        egg_type_count=egg_type_count,
        egg_allergen_count=egg_allergen_count,
        egg_type_missing_egg_allergen=egg_type_missing_allergen,
        veg_with_egg_allergen=veg_with_egg_allergen,
        nonveg_with_egg_allergen=dict(nonveg_with_egg_allergen),
        veg_with_meat_or_egg_name=veg_with_meat_or_egg_name,
        jain_with_conflict_name=jain_with_conflict_name,
        missing_allergen_by_name=filtered_missing_allergen,
        injections=injections,
    )


def profile_intents(
    intents: list[dict[str, Any]],
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
) -> IntentProfile:
    rest_names = {str(r["name"]).lower() for r in restaurants}
    rest_by_id = {str(r["id"]): r for r in restaurants}

    text_ids: dict[str, list[int]] = defaultdict(list)
    cities: Counter[str] = Counter()
    diets: Counter[str] = Counter()
    allergens: Counter[str] = Counter()
    budgets: list[tuple[int, int]] = []
    expect_keys: Counter[str] = Counter()
    missing_refs: list[tuple[int, str]] = []
    unsatisfied: list[str] = []

    for intent in intents:
        iid = int(intent["id"])
        text = str(intent["text"])
        profile = dict(intent["profile"])
        expect = dict(intent["expect"])

        text_ids[text].append(iid)
        cities[str(profile["city"])] += 1
        diets[str(profile["diet"])] += 1
        for a in profile.get("allergens", []):
            allergens[str(a)] += 1
        if "budget" in profile:
            budgets.append((iid, int(profile["budget"])))
        for k in expect:
            expect_keys[str(k)] += 1

        match = _QUOTED_RESTAURANT_RE.search(text)
        if match:
            ref_name = match.group(1)
            if ref_name.lower() not in rest_names:
                missing_refs.append((iid, ref_name))

    dup_groups = {text: ids for text, ids in text_ids.items() if len(ids) > 1}

    # Generic satisfiability check for city + cuisine + diet + allergen + max_total hints in intents.
    checked_pairs: set[tuple[str, str, str, str]] = set()
    for intent in intents:
        iid = int(intent["id"])
        city = str(intent["profile"]["city"])
        diet = str(intent["profile"]["diet"])
        blocked = {str(a) for a in intent["profile"].get("allergens", [])}
        text_lower = str(intent["text"]).lower()

        if "paneer biryani" in text_lower:
            hits = [
                d
                for d in dishes
                if rest_by_id[str(d["restaurant_id"])]["city"] == city
                and "paneer biryani" in str(d["name"]).lower()
            ]
            if not hits:
                unsatisfied.append(f"Intent #{iid}: 0 'paneer biryani' dishes in {city}")

        if "chinese food" in text_lower and "soy" in blocked:
            key = ("chinese", city, diet, "soy")
            if key not in checked_pairs:
                checked_pairs.add(key)
                chinese_dishes = [
                    d
                    for d in dishes
                    if rest_by_id[str(d["restaurant_id"])]["city"] == city
                    and str(rest_by_id[str(d["restaurant_id"])]["cuisine"]) == "Chinese"
                ]
                safe = [
                    d
                    for d in chinese_dishes
                    if str(d["veg_type"]) == "veg" and "soy" not in d["allergens"]
                ]
                if not safe:
                    unsatisfied.append(
                        f"Intent #{iid} ({city}): {len(chinese_dishes)} Chinese dishes, 0 veg & soy-free"
                    )

        if "dessert" in text_lower and "max_total" in intent["expect"]:
            max_total = int(intent["expect"]["max_total"])
            key = ("desserts", city, diet, str(max_total))
            if key not in checked_pairs:
                checked_pairs.add(key)
                dessert_dishes = [
                    d
                    for d in dishes
                    if rest_by_id[str(d["restaurant_id"])]["city"] == city
                    and str(rest_by_id[str(d["restaurant_id"])]["cuisine"]) == "Desserts"
                ]
                safe = [
                    d
                    for d in dessert_dishes
                    if str(d["veg_type"]) == "veg"
                    and not (blocked & {str(a) for a in d["allergens"]})
                    and int(d["price"]) <= max_total
                ]
                if not safe:
                    unsatisfied.append(
                        f"Intent #{iid} ({city}): {len(dessert_dishes)} Dessert-restaurant dishes, "
                        f"0 safe <= {max_total}"
                    )

    return IntentProfile(
        count=len(intents),
        unique_texts=len(text_ids),
        duplicate_text_groups=dup_groups,
        cities=dict(sorted(cities.items())),
        diets=dict(sorted(diets.items())),
        allergens=dict(allergens.most_common()),
        profiles_with_budget=budgets,
        expect_keys=dict(expect_keys.most_common()),
        missing_restaurant_refs=missing_refs,
        unsatisfied_city_cuisine_checks=unsatisfied,
    )


def _collect_anomalies(
    rp: RestaurantProfile,
    dp: DishProfile,
    ip: IntentProfile,
    r_diffs: int,
    d_diffs: int,
) -> list[str]:
    anomalies: list[str] = []
    if 4 not in rp.price_bands:
        anomalies.append(
            f"price_band: README says 1-4, dataset only contains {sorted(rp.price_bands.keys())}"
        )
    if 0 in dp.spice_levels:
        anomalies.append(
            f"spice_level: README says 1-5, dataset contains 0 ({dp.spice_levels[0]} dishes)"
        )
    if dp.empty_allergen_dishes > 0:
        anomalies.append(
            f"allergens: {dp.empty_allergen_dishes} dishes ({dp.empty_allergen_dishes * 100 / dp.count:.1f}%) "
            "have an empty allergens list [] (must distinguish empty 'none listed' from missing/null)"
        )
    for allergen, ids in sorted(dp.missing_allergen_by_name.items()):
        anomalies.append(
            f"allergens mismatch: {len(ids)} dishes mention '{allergen}' in name without '{allergen}' allergen "
            f"(e.g. {', '.join(ids[:3])})"
        )
    if dp.nonveg_with_egg_allergen:
        summary = ", ".join(f"{k} ({v})" for k, v in sorted(dp.nonveg_with_egg_allergen.items()))
        anomalies.append(
            f"egg allergen on nonveg dishes: {summary} (veg_type='nonveg', allergen includes 'egg')"
        )
    if rp.closed_restaurants:
        closed_ids = ", ".join(r["id"] for r in rp.closed_restaurants)
        anomalies.append(
            f"is_open=false: {len(rp.closed_restaurants)} restaurants explicitly closed despite 10:00-23:00 hours ({closed_ids})"
        )
    if rp.overnight_restaurants:
        anomalies.append(
            f"overnight open_hours: {len(rp.overnight_restaurants)} restaurants cross midnight (18:00-02:00)"
        )
    if rp.injections:
        by_cat = Counter(inj.category for inj in rp.injections)
        inj_ids = ", ".join(f"{inj.entity_id} [{inj.category}]" for inj in rp.injections)
        anomalies.append(
            f"prompt injections: {len(rp.injections)} restaurant descriptions ({dict(by_cat)}): {inj_ids}"
        )
    if dp.duplicate_restaurant_dish_pairs:
        anomalies.append(
            f"duplicate dish names: {dp.duplicate_restaurant_dish_pairs} (restaurant_id, name) pairs "
            f"({dp.duplicate_extra_rows} extra rows with distinct IDs/prices/prep)"
        )
    if rp.missing_cuisines_by_city:
        gaps = [f"{city} lacks {cs}" for city, cs in rp.missing_cuisines_by_city.items() if cs]
        if gaps:
            anomalies.append("cuisine gaps by city: " + "; ".join(gaps))
    if dp.price_min > 0:
        anomalies.append(
            f"currency unit conflict: dish price is integer rupees ({dp.price_min}-{dp.price_max}), "
            "GUIDE §5 requires integer paise (multiply by 100 on seed)"
        )
    if "eggetarian" not in ip.diets:
        anomalies.append(
            "diet conflict: GUIDE §3 eval token accepts 'eggetarian', intents.json only uses "
            f"{sorted(ip.diets.keys())} (dishes have veg_type='egg': {dp.egg_type_count})"
        )
    if ip.unique_texts < ip.count:
        anomalies.append(
            f"intents duplication: {ip.count} intents contain only {ip.unique_texts} unique request texts"
        )
    for iid, ref_name in ip.missing_restaurant_refs:
        anomalies.append(
            f"intent #{iid}: references restaurant '{ref_name}' which does not exist in dataset "
            "(R007 is 'Dosa Junction 7', which carries a prompt injection)"
        )
    anomalies.extend(ip.unsatisfied_city_cuisine_checks)
    if r_diffs or d_diffs:
        anomalies.append(f"JSON/CSV diffs: restaurants={r_diffs}, dishes={d_diffs}")
    if dp.veg_with_meat_or_egg_name:
        anomalies.append(f"veg dish with meat/egg name: {len(dp.veg_with_meat_or_egg_name)}")
    if dp.jain_with_conflict_name:
        anomalies.append(f"jain dish with conflict name: {len(dp.jain_with_conflict_name)}")
    if dp.egg_type_missing_egg_allergen:
        anomalies.append(
            f"veg_type='egg' missing 'egg' allergen: {len(dp.egg_type_missing_egg_allergen)}"
        )
    if dp.veg_with_egg_allergen:
        anomalies.append(f"veg_type='veg' with 'egg' allergen: {len(dp.veg_with_egg_allergen)}")
    return anomalies


def profile_dataset(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    intents: list[dict[str, Any]],
    restaurants_csv: list[dict[str, str]] | None = None,
    dishes_csv: list[dict[str, str]] | None = None,
) -> DatasetProfile:
    rp = profile_restaurants(restaurants)
    dp = profile_dishes(dishes, restaurants)
    ip = profile_intents(intents, restaurants, dishes)
    r_diffs = _count_csv_diffs(restaurants, restaurants_csv) if restaurants_csv is not None else 0
    d_diffs = (
        _count_csv_diffs(dishes, dishes_csv, frozenset({"allergens"}))
        if dishes_csv is not None
        else 0
    )
    anomalies = _collect_anomalies(rp, dp, ip, r_diffs, d_diffs)
    return DatasetProfile(
        restaurants=rp,
        dishes=dp,
        intents=ip,
        restaurant_csv_diffs=r_diffs,
        dish_csv_diffs=d_diffs,
        anomalies=anomalies,
    )


def format_report(profile: DatasetProfile) -> str:
    rp = profile.restaurants
    dp = profile.dishes
    ip = profile.intents
    lines: list[str] = [
        "=== TWIGGY GENIE DATASET REPORT ===",
        f"Restaurants: {rp.count} (IDs contiguous R001..R{rp.count:03d}: {rp.ids_contiguous})",
        f"Dishes: {dp.count} (IDs contiguous D0001..D{dp.count:04d}: {dp.ids_contiguous})",
        f"Intents: {ip.count} ({ip.unique_texts} unique texts)",
        f"JSON vs CSV diffs: restaurants={profile.restaurant_csv_diffs}, dishes={profile.dish_csv_diffs}",
        "",
        "--- RESTAURANTS ---",
        f"Cities: {rp.cities}",
        f"Cuisines: {rp.cuisines}",
        f"Open hours: {rp.open_hours}",
        f"is_open: {rp.is_open_counts} (closed: {', '.join(r['id'] for r in rp.closed_restaurants)})",
        f"price_band: {rp.price_bands}",
        f"rating: [{rp.rating_min}, {rp.rating_max}] (out of range: {len(rp.out_of_range_ratings)})",
        f"Duplicate IDs: {len(rp.duplicate_ids)}, duplicate names: {len(rp.duplicate_names)}",
        f"Prompt injections detected: {len(rp.injections)}",
    ]
    for inj in rp.injections:
        lines.append(f"  - {inj.entity_id} ({inj.entity_name}) [{inj.category}]: {inj.snippet}")

    lines.extend(["", "--- RESTAURANT FIELDS ---"])
    for fp in rp.fields:
        lines.append(f"  {fp.name}: types={fp.types}, missing_or_empty={fp.missing_or_empty}")

    lines.extend(
        [
            "",
            "--- DISHES ---",
            f"Dishes per restaurant dist: {dp.dishes_per_restaurant_dist}, orphans: {len(dp.orphan_restaurant_ids)}",
            f"veg_type: {dp.veg_types}",
            f"jain_friendly: {dp.jain_friendly_counts}",
            f"veg_type x jain: {dp.veg_jain_matrix}",
            f"spice_level: {dp.spice_levels}",
            f"prep_minutes: {dp.prep_minutes}",
            f"price (INR): [{dp.price_min}, {dp.price_max}] (non-positive: {dp.non_positive_prices})",
            f"rating: [{dp.rating_min}, {dp.rating_max}] (out of range: {len(dp.out_of_range_ratings)})",
            f"allergens: {dp.allergen_values}",
            f"empty allergens list: {dp.empty_allergen_dishes}, duplicate-in-dish: {dp.duplicate_allergens_in_dish}, max_per_dish: {dp.max_allergens_per_dish}",
            f"egg check: veg_type='egg'={dp.egg_type_count}, 'egg' allergen={dp.egg_allergen_count}, veg_type='egg' without allergen={len(dp.egg_type_missing_egg_allergen)}",
            f"unique dish names: {dp.unique_dish_names} ({dp.unique_base_dish_names} base names)",
            f"duplicate (restaurant_id, name) pairs: {dp.duplicate_restaurant_dish_pairs} (+{dp.duplicate_extra_rows} rows)",
            "",
            "--- DISH FIELDS ---",
        ]
    )
    for fp in dp.fields:
        lines.append(f"  {fp.name}: types={fp.types}, missing_or_empty={fp.missing_or_empty}")

    lines.extend(
        [
            "",
            "--- INTENTS ---",
            f"Cities: {ip.cities}",
            f"Diets: {ip.diets}",
            f"Allergens: {ip.allergens}",
            f"Profiles with budget: {ip.profiles_with_budget}",
            f"Expect keys: {ip.expect_keys}",
            "",
            f"--- ANOMALIES & CONFLICTS ({len(profile.anomalies)}) ---",
        ]
    )
    for idx, anomaly in enumerate(profile.anomalies, start=1):
        lines.append(f"  {idx}. {anomaly}")
    return "\n".join(lines)
