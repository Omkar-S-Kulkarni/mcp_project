"""Keyless Open-Meteo weather client with TTL cache, fallback, and safe open suggestions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.cache import TTLCache
from backend.app.core.commerce import (
    compute_eta_minutes,
    is_restaurant_open_now,
    resolve_user_location,
)
from backend.app.core.preferences import meal_window_for_time
from backend.app.core.safety import DishSafetyInput, check_dish
from backend.app.core.weather_suggestions import (
    WeatherContext,
    contextual_preference_profile,
    interpret_wmo_weather,
)
from backend.app.db.models import Dish, Profile, Restaurant
from backend.app.schemas.profile import ContextualSuggestionItemOut, ContextualSuggestionsOut
from backend.app.services.auth import AuthenticatedUser

_WEATHER_CACHE: TTLCache[WeatherContext] = TTLCache(ttl_seconds=600.0, max_entries=128)
_OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


def clear_weather_cache() -> None:
    """Clear cached weather responses (mainly for tests)."""
    _WEATHER_CACHE.clear()


def fetch_weather_for_coords(
    lat: float,
    lng: float,
    *,
    http_get: Callable[..., Any] | None = None,
) -> WeatherContext:
    """Fetch current weather from keyless Open-Meteo with TTL cache and graceful fallback."""
    cache_key = f"{lat:.2f},{lng:.2f}"
    cached = _WEATHER_CACHE.get(cache_key)
    if cached is not None:
        return WeatherContext(
            condition=cached.condition,
            temperature_c=cached.temperature_c,
            summary=cached.summary,
            source="cache",
        )

    getter = http_get or httpx.get
    try:
        resp = getter(
            _OPEN_METEO_URL,
            params={
                "latitude": round(lat, 4),
                "longitude": round(lng, 4),
                "current": "temperature_2m,weather_code",
            },
            timeout=2.5,
        )
        resp.raise_for_status()
        payload = resp.json()
        current = payload.get("current") if isinstance(payload, dict) else None
        if not isinstance(current, dict):
            raise ValueError("Missing 'current' block in weather response")
        raw_temp = current.get("temperature_2m")
        raw_code = current.get("weather_code")
        temp_c = float(raw_temp) if isinstance(raw_temp, (int, float)) else None
        code = int(raw_code) if isinstance(raw_code, (int, float)) else None
        ctx = interpret_wmo_weather(weather_code=code, temperature_c=temp_c, source="open-meteo")
        _WEATHER_CACHE.set(cache_key, ctx)
        return ctx
    except Exception:
        return WeatherContext(
            condition="pleasant",
            temperature_c=None,
            summary="weather unavailable (using time-of-day fallback)",
            source="fallback",
        )


def get_contextual_suggestions(
    session: Session,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
    weather_fetcher: Callable[[float, float], WeatherContext] | None = None,
    limit: int = 5,
) -> ContextualSuggestionsOut:
    """Return time-and-weather dish suggestions filtered by user safety and opening hours."""
    settings = get_settings()
    current_time = now if now is not None else datetime.now(UTC)
    meal_window = meal_window_for_time(current_time)

    profile = session.scalar(select(Profile).where(Profile.user_id == user.user_id))
    profile_coords: tuple[float, float] | None = None
    profile_city = user.city
    if profile is not None:
        profile_city = profile.city or user.city
        if profile.lat is not None and profile.lng is not None:
            profile_coords = (profile.lat, profile.lng)
    location = resolve_user_location(
        profile_coords=profile_coords,
        profile_city=profile_city,
        target_city=profile_city,
    )

    if location.coords is not None:
        fetcher = weather_fetcher or (lambda lt, lg: fetch_weather_for_coords(lt, lg))
        weather = fetcher(location.coords[0], location.coords[1])
    else:
        weather = WeatherContext(
            condition="pleasant",
            temperature_c=None,
            summary="pleasant weather (default)",
            source="fallback",
        )

    keywords, cuisines, reason_label = contextual_preference_profile(
        meal_window=meal_window,
        condition=weather.condition,
    )

    city_restaurants = list(
        session.scalars(
            select(Restaurant).where(Restaurant.city == profile_city, Restaurant.is_open.is_(True))
        ).all()
    )
    open_restaurants: dict[str, Restaurant] = {}
    for rest in city_restaurants:
        ok, _ = is_restaurant_open_now(
            is_open_flag=rest.is_open,
            open_hours=rest.open_hours,
            now=current_time,
            timezone_name=settings.timezone,
        )
        if ok:
            open_restaurants[rest.id] = rest

    if not open_restaurants:
        return ContextualSuggestionsOut(
            meal_window=meal_window,
            weather_condition=weather.condition,
            weather_source=weather.source,
            temperature_c=weather.temperature_c,
            weather_summary=weather.summary,
            city=profile_city,
            suggestions=[],
        )

    dishes = list(
        session.scalars(select(Dish).where(Dish.restaurant_id.in_(open_restaurants.keys()))).all()
    )
    scored: list[tuple[tuple[int, float, int, str], ContextualSuggestionItemOut]] = []
    for dish in dishes:
        safety = check_dish(
            DishSafetyInput(
                id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                allergens=dish.allergens,
            ),
            user.constraints,
        )
        if not safety.ok:
            continue

        rest = open_restaurants[dish.restaurant_id]
        name_lower = dish.name.lower()
        kw_hits = sum(1 for kw in keywords if kw in name_lower)
        cuisine_hit = 1 if rest.cuisine in cuisines else 0
        relevance = kw_hits * 2 + cuisine_hit
        eta = compute_eta_minutes(
            max_prep_minutes=dish.prep_minutes,
            restaurant_coords=(rest.lat, rest.lng),
            user_coords=location.coords,
            minutes_per_km=settings.default_minutes_per_km,
        )
        scored.append(
            (
                (relevance, dish.rating, -dish.price_paise, dish.id),
                ContextualSuggestionItemOut(
                    dish_id=dish.id,
                    dish_name=dish.name,
                    restaurant_id=rest.id,
                    restaurant_name=rest.name,
                    cuisine=rest.cuisine,
                    price_paise=dish.price_paise,
                    eta_minutes=eta,
                    rating=dish.rating,
                    reason=reason_label,
                ),
            )
        )

    scored.sort(key=lambda pair: pair[0], reverse=True)
    # Keep at most 1 dish per restaurant for variety.
    picked: list[ContextualSuggestionItemOut] = []
    seen_rests: set[str] = set()
    for _key, item in scored:
        if item.restaurant_id in seen_rests:
            continue
        seen_rests.add(item.restaurant_id)
        picked.append(item)
        if len(picked) >= limit:
            break

    return ContextualSuggestionsOut(
        meal_window=meal_window,
        weather_condition=weather.condition,
        weather_source=weather.source,
        temperature_c=weather.temperature_c,
        weather_summary=weather.summary,
        city=profile_city,
        suggestions=picked,
    )
