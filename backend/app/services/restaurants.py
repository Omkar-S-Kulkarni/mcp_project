"""Unified restaurant + dish search service (shared by REST and MCP layers)."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.cache import TTLCache
from backend.app.core.commerce import (
    EtaBreakdown,
    ResolvedLocation,
    compute_eta_breakdown,
    haversine_km,
    is_restaurant_open_now,
    resolve_user_location,
    unknown_city_message,
)
from backend.app.core.safety import (
    Diet,
    DishSafetyInput,
    SafetyConstraints,
    check_dish,
    merge_constraints,
)
from backend.app.core.search import score_and_explain, tokenize_dish_query
from backend.app.db.models import Dish, Profile, Restaurant
from backend.app.schemas.eta import EtaBreakdownOut
from backend.app.schemas.restaurant import DishMatchOut, RestaurantListResponse, RestaurantOut


@dataclass(frozen=True)
class _CachedDish:
    id: str
    restaurant_id: str
    name: str
    name_lower: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    price_paise: int
    prep_minutes: int
    rating: float
    safety_input: DishSafetyInput


@dataclass(frozen=True)
class _CachedRestaurant:
    id: str
    name: str
    name_lower: str
    city: str
    city_lower: str
    cuisine: str
    cuisine_lower: str
    description: str
    description_lower: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


@dataclass(frozen=True)
class _CatalogSnapshot:
    cities: list[str]
    restaurants: list[_CachedRestaurant]
    dishes_by_restaurant: dict[str, list[_CachedDish]]


_CATALOG_CACHE: TTLCache[_CatalogSnapshot] = TTLCache(ttl_seconds=15.0, max_entries=32)
_CATALOG_BUILD_LOCK = threading.Lock()


def clear_catalog_cache() -> None:
    """Clear the cached restaurant/dish search catalog."""
    _CATALOG_CACHE.clear()


def _get_catalog_snapshot(session: Session) -> _CatalogSnapshot:
    bind = session.get_bind()
    cache_key = str(getattr(bind, "url", id(bind)))
    cached = _CATALOG_CACHE.get(cache_key)
    if cached is not None:
        return cached
    with _CATALOG_BUILD_LOCK:
        cached = _CATALOG_CACHE.get(cache_key)
        if cached is not None:
            return cached

        rest_rows = list(session.scalars(select(Restaurant)).all())
        dish_rows = list(session.scalars(select(Dish)).all())

        cities = sorted({r.city for r in rest_rows})
        restaurants = [
            _CachedRestaurant(
                id=r.id,
                name=r.name,
                name_lower=r.name.lower(),
                city=r.city,
                city_lower=r.city.lower(),
                cuisine=r.cuisine,
                cuisine_lower=r.cuisine.lower(),
                description=r.description,
                description_lower=r.description.lower(),
                lat=r.lat,
                lng=r.lng,
                rating=r.rating,
                open_hours=r.open_hours,
                is_open=r.is_open,
                price_band=r.price_band,
            )
            for r in rest_rows
        ]
        dishes_by_restaurant: dict[str, list[_CachedDish]] = {}
        for d in dish_rows:
            dishes_by_restaurant.setdefault(d.restaurant_id, []).append(
                _CachedDish(
                    id=d.id,
                    restaurant_id=d.restaurant_id,
                    name=d.name,
                    name_lower=d.name.lower(),
                    veg_type=d.veg_type,
                    jain_friendly=d.jain_friendly,
                    spice_level=d.spice_level,
                    price_paise=d.price_paise,
                    prep_minutes=d.prep_minutes,
                    rating=d.rating,
                    safety_input=DishSafetyInput(
                        id=d.id,
                        name=d.name,
                        veg_type=d.veg_type,
                        jain_friendly=d.jain_friendly,
                        allergens=d.allergens,
                    ),
                )
            )
        snap = _CatalogSnapshot(
            cities=cities,
            restaurants=restaurants,
            dishes_by_restaurant=dishes_by_restaurant,
        )
        _CATALOG_CACHE.set(cache_key, snap)
        return snap


@dataclass(frozen=True)
class SearchParams:
    q: str | None = None
    city: str | None = None
    cuisine: str | None = None
    diet: Diet | None = None
    dish_query: str | None = None
    min_price_rupees: int | None = None
    max_price_rupees: int | None = None
    min_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    max_eta_minutes: int | None = None
    open_only: bool = False
    limit: int = 50
    offset: int = 0
    max_matching_dishes: int = 3
    include_description_in_search: bool = True


def _resolve_location(
    session: Session,
    user_id: str | None,
    explicit_coords: tuple[float, float] | None,
    target_city: str | None,
) -> ResolvedLocation:
    profile_coords: tuple[float, float] | None = None
    profile_city: str | None = None
    if user_id is not None:
        profile = session.scalar(select(Profile).where(Profile.user_id == user_id))
        if profile is not None:
            profile_city = profile.city
            if profile.lat is not None and profile.lng is not None:
                profile_coords = (profile.lat, profile.lng)
    return resolve_user_location(
        explicit_coords=explicit_coords,
        profile_coords=profile_coords,
        profile_city=profile_city,
        target_city=target_city,
    )


def search_restaurants(
    session: Session,
    params: SearchParams,
    *,
    profile_constraints: SafetyConstraints | None = None,
    user_id: str | None = None,
    user_coords: tuple[float, float] | None = None,
    now: datetime | None = None,
) -> RestaurantListResponse:
    """Filter, safety-check, rank, and paginate restaurants with inline matching safe dishes."""
    settings = get_settings()
    # Tighten-only: session diet filter can never loosen an authenticated user's profile diet.
    if profile_constraints is not None:
        effective_constraints: SafetyConstraints | None = merge_constraints(
            profile_constraints, session_diet=params.diet
        )
    elif params.diet is not None:
        effective_constraints = SafetyConstraints(diet=params.diet)
    else:
        effective_constraints = None

    dish_tokens = tokenize_dish_query(params.dish_query)
    has_raw_dish_query = bool(params.dish_query and params.dish_query.strip())
    has_dish_filter = (
        any(
            val is not None
            for val in (
                effective_constraints,
                params.min_price_rupees,
                params.max_price_rupees,
                params.min_spice,
                params.max_spice,
                params.max_eta_minutes,
            )
        )
        or has_raw_dish_query
    )
    min_paise = params.min_price_rupees * 100 if params.min_price_rupees is not None else None
    max_paise = params.max_price_rupees * 100 if params.max_price_rupees is not None else None
    catalog = _get_catalog_snapshot(session)
    cities = catalog.cities
    known_cities = {c.lower() for c in cities}
    if params.city and params.city.strip() and params.city.strip().lower() not in known_cities:
        return RestaurantListResponse(
            items=[],
            total=0,
            limit=params.limit,
            offset=params.offset,
            has_more=False,
            cities=cities,
            location_used=None,
            note=unknown_city_message(params.city),
        )

    location = _resolve_location(session, user_id, user_coords, params.city)

    city_filter = params.city.strip().lower() if params.city and params.city.strip() else None
    cuisine_filter = (
        params.cuisine.strip().lower() if params.cuisine and params.cuisine.strip() else None
    )
    q_filter = params.q.strip().lower() if params.q and params.q.strip() else None

    current_time = now if now is not None else datetime.now(UTC)
    open_status_by_id: dict[str, tuple[bool, str]] = {}
    restaurants: list[_CachedRestaurant] = []
    for rest in catalog.restaurants:
        if city_filter is not None and rest.city_lower != city_filter:
            continue
        if cuisine_filter is not None and rest.cuisine_lower != cuisine_filter:
            continue
        if params.min_rating is not None and rest.rating < params.min_rating:
            continue
        if params.open_only and not rest.is_open:
            continue
        if q_filter is not None:
            matched_q = q_filter in rest.name_lower or q_filter in rest.cuisine_lower
            if params.include_description_in_search:
                matched_q = matched_q or (q_filter in rest.description_lower)
            if not matched_q:
                continue
        is_open_now, open_reason = is_restaurant_open_now(
            is_open_flag=rest.is_open,
            open_hours=rest.open_hours,
            now=current_time,
            timezone_name=settings.timezone,
        )
        open_status_by_id[rest.id] = (is_open_now, open_reason)
        if params.open_only and not is_open_now:
            continue
        restaurants.append(rest)

    dishes_by_restaurant = catalog.dishes_by_restaurant

    ranked_raw: list[
        tuple[
            float,
            str,
            _CachedRestaurant,
            list[tuple[_CachedDish, int]],
            int | None,
            int | None,
            int | None,
            str,
        ]
    ] = []

    for rest in restaurants:
        matched_raw: list[tuple[_CachedDish, int]] = []
        best_eta: int | None = None
        best_prep: int | None = None
        min_price: int | None = None
        if has_dish_filter or params.max_matching_dishes > 0:
            if location.coords is None:
                travel_minutes = 10
            else:
                raw_dist = haversine_km(rest.lat, rest.lng, location.coords[0], location.coords[1])
                travel_minutes = round(raw_dist * settings.default_minutes_per_km)

            dishes = dishes_by_restaurant.get(rest.id, [])
            for dish in dishes:
                if (
                    effective_constraints is not None
                    and not check_dish(dish.safety_input, effective_constraints).ok
                ):
                    continue
                if min_paise is not None and dish.price_paise < min_paise:
                    continue
                if max_paise is not None and dish.price_paise > max_paise:
                    continue
                if params.min_spice is not None and dish.spice_level < params.min_spice:
                    continue
                if params.max_spice is not None and dish.spice_level > params.max_spice:
                    continue
                if dish_tokens and not all(tok in dish.name_lower for tok in dish_tokens):
                    continue
                eta = max(1, dish.prep_minutes + travel_minutes)
                if params.max_eta_minutes is not None and eta > params.max_eta_minutes:
                    continue

                if best_eta is None or eta < best_eta:
                    best_eta = eta
                    best_prep = dish.prep_minutes
                if min_price is None or dish.price_paise < min_price:
                    min_price = dish.price_paise
                matched_raw.append((dish, eta))

            if has_dish_filter and not matched_raw:
                continue

        score, reason = score_and_explain(
            rating=rest.rating,
            matching_count=len(matched_raw),
            best_eta_minutes=best_eta,
            min_price_paise=min_price,
            has_dish_query=has_raw_dish_query,
        )
        ranked_raw.append(
            (score, rest.id, rest, matched_raw, best_eta, best_prep, min_price, reason)
        )

    ranked_raw.sort(key=lambda entry: (-entry[0], entry[1]))
    total = len(ranked_raw)
    page: list[RestaurantOut] = []
    for score, _rid, rest, matched_raw, best_eta, best_prep, min_price, reason in ranked_raw[
        params.offset : params.offset + params.limit
    ]:
        matched_raw.sort(key=lambda pair: (-pair[0].rating, pair[0].price_paise, pair[0].id))
        matched_dishes = [
            DishMatchOut(
                id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                price_paise=dish.price_paise,
                prep_minutes=dish.prep_minutes,
                eta_minutes=eta,
                rating=dish.rating,
            )
            for dish, eta in matched_raw[: params.max_matching_dishes]
        ]
        eta_breakdown_out: EtaBreakdownOut | None = None
        if best_prep is not None:
            bd: EtaBreakdown = compute_eta_breakdown(
                max_prep_minutes=best_prep,
                restaurant_coords=(rest.lat, rest.lng),
                user_coords=location.coords,
                minutes_per_km=settings.default_minutes_per_km,
                location_source=location.source,
                location_label=location.label,
            )
            eta_breakdown_out = EtaBreakdownOut(
                eta_minutes=bd.eta_minutes,
                prep_minutes=bd.prep_minutes,
                distance_km=bd.distance_km,
                minutes_per_km=bd.minutes_per_km,
                travel_minutes=bd.travel_minutes,
                location_source=bd.location_source,
                location_label=bd.location_label,
                summary=bd.summary,
            )
        is_open_now, open_reason = open_status_by_id[rest.id]
        page.append(
            RestaurantOut(
                id=rest.id,
                name=rest.name,
                city=rest.city,
                cuisine=rest.cuisine,
                description=rest.description,
                lat=rest.lat,
                lng=rest.lng,
                rating=rest.rating,
                open_hours=rest.open_hours,
                is_open=rest.is_open,
                is_open_now=is_open_now,
                open_status_reason=open_reason,
                price_band=rest.price_band,
                estimated_eta_minutes=best_eta,
                eta_breakdown=eta_breakdown_out,
                matching_safe_dishes=len(matched_raw),
                min_matching_price_paise=min_price,
                rank_score=score,
                rank_reason=reason,
                matching_dishes=matched_dishes,
            )
        )
    note = None
    if not page:
        city_hint = f" in {params.city.strip()}" if params.city and params.city.strip() else ""
        note = (
            f"No restaurants matched{city_hint}. Try loosening price, dish, spice, or ETA filters."
        )

    return RestaurantListResponse(
        items=page,
        total=total,
        limit=params.limit,
        offset=params.offset,
        has_more=(params.offset + len(page)) < total,
        cities=cities,
        location_used=location.label,
        note=note,
    )


def list_restaurants(
    session: Session,
    *,
    q: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    diet: Diet | None = None,
    dish_query: str | None = None,
    min_price_rupees: int | None = None,
    max_price_rupees: int | None = None,
    min_rating: float | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    constraints: SafetyConstraints | None = None,
    user_id: str | None = None,
    user_coords: tuple[float, float] | None = None,
    now: datetime | None = None,
) -> RestaurantListResponse:
    """Backwards-compatible wrapper around search_restaurants."""
    return search_restaurants(
        session,
        SearchParams(
            q=q,
            city=city,
            cuisine=cuisine,
            diet=diet,
            dish_query=dish_query,
            min_price_rupees=min_price_rupees,
            max_price_rupees=max_price_rupees,
            min_rating=min_rating,
            min_spice=min_spice,
            max_spice=max_spice,
            max_eta_minutes=max_eta_minutes,
            open_only=open_only,
            limit=limit,
            offset=offset,
        ),
        profile_constraints=constraints,
        user_id=user_id,
        user_coords=user_coords,
        now=now,
    )
