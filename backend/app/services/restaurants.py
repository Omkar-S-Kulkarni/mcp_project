"""Unified restaurant + dish search service (shared by REST and MCP layers)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.commerce import compute_eta_minutes, is_restaurant_open_now
from backend.app.core.safety import (
    Diet,
    DishSafetyInput,
    SafetyConstraints,
    check_dish,
    merge_constraints,
)
from backend.app.core.search import score_and_explain, tokenize_dish_query
from backend.app.db.models import Dish, Profile, Restaurant
from backend.app.schemas.restaurant import DishMatchOut, RestaurantListResponse, RestaurantOut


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


def _resolve_user_coords(
    session: Session,
    user_id: str | None,
    explicit_coords: tuple[float, float] | None,
) -> tuple[float, float] | None:
    if explicit_coords is not None:
        return explicit_coords
    if user_id is None:
        return None
    profile = session.scalar(select(Profile).where(Profile.user_id == user_id))
    if profile is not None and profile.lat is not None and profile.lng is not None:
        return (profile.lat, profile.lng)
    return None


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
    resolved_coords = _resolve_user_coords(session, user_id, user_coords)

    stmt = select(Restaurant)
    if params.city and params.city.strip():
        stmt = stmt.where(func.lower(Restaurant.city) == params.city.strip().lower())
    if params.cuisine and params.cuisine.strip():
        stmt = stmt.where(func.lower(Restaurant.cuisine) == params.cuisine.strip().lower())
    if params.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= params.min_rating)
    if params.open_only:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if params.q and params.q.strip():
        term = f"%{params.q.strip().lower()}%"
        clauses = [
            func.lower(Restaurant.name).like(term),
            func.lower(Restaurant.cuisine).like(term),
        ]
        if params.include_description_in_search:
            clauses.append(func.lower(Restaurant.description).like(term))
        stmt = stmt.where(or_(*clauses))

    restaurants = list(session.scalars(stmt).all())
    if params.open_only and now is not None:
        restaurants = [
            rest
            for rest in restaurants
            if is_restaurant_open_now(
                is_open_flag=rest.is_open,
                open_hours=rest.open_hours,
                now=now,
                timezone_name=settings.timezone,
            )[0]
        ]

    dishes_by_restaurant: dict[str, list[Dish]] = {}
    if restaurants and (has_dish_filter or params.max_matching_dishes > 0):
        rest_ids = [rest.id for rest in restaurants]
        all_dishes = session.scalars(select(Dish).where(Dish.restaurant_id.in_(rest_ids))).all()
        for dish in all_dishes:
            dishes_by_restaurant.setdefault(dish.restaurant_id, []).append(dish)

    ranked: list[tuple[float, str, RestaurantOut]] = []

    for rest in restaurants:
        matched_dishes: list[DishMatchOut] = []
        best_eta: int | None = None
        min_price: int | None = None
        if has_dish_filter or params.max_matching_dishes > 0:
            dishes = dishes_by_restaurant.get(rest.id, [])
            for dish in dishes:
                if (
                    effective_constraints is not None
                    and not check_dish(
                        DishSafetyInput(
                            id=dish.id,
                            name=dish.name,
                            veg_type=dish.veg_type,
                            jain_friendly=dish.jain_friendly,
                            allergens=dish.allergens,
                        ),
                        effective_constraints,
                    ).ok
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
                if dish_tokens:
                    name_lower = dish.name.lower()
                    if not all(tok in name_lower for tok in dish_tokens):
                        continue
                eta = compute_eta_minutes(
                    max_prep_minutes=dish.prep_minutes,
                    restaurant_coords=(rest.lat, rest.lng),
                    user_coords=resolved_coords,
                    minutes_per_km=settings.default_minutes_per_km,
                )
                if params.max_eta_minutes is not None and eta > params.max_eta_minutes:
                    continue

                if best_eta is None or eta < best_eta:
                    best_eta = eta
                if min_price is None or dish.price_paise < min_price:
                    min_price = dish.price_paise
                matched_dishes.append(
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
                )

            if has_dish_filter and not matched_dishes:
                continue

        matched_dishes.sort(key=lambda d: (-d.rating, d.price_paise, d.id))
        score, reason = score_and_explain(
            rating=rest.rating,
            matching_count=len(matched_dishes),
            best_eta_minutes=best_eta,
            min_price_paise=min_price,
            has_dish_query=has_raw_dish_query,
        )
        out = RestaurantOut(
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
            price_band=rest.price_band,
            estimated_eta_minutes=best_eta,
            matching_safe_dishes=len(matched_dishes),
            min_matching_price_paise=min_price,
            rank_score=score,
            rank_reason=reason,
            matching_dishes=matched_dishes[: params.max_matching_dishes],
        )
        ranked.append((score, rest.id, out))

    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    total = len(ranked)
    page = [entry[2] for entry in ranked[params.offset : params.offset + params.limit]]
    cities = list(
        session.scalars(select(Restaurant.city).distinct().order_by(Restaurant.city.asc())).all()
    )

    return RestaurantListResponse(
        items=page,
        total=total,
        limit=params.limit,
        offset=params.offset,
        has_more=(params.offset + len(page)) < total,
        cities=cities,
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
