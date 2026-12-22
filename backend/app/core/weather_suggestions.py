"""Pure time-and-weather suggestion rules (no network or database I/O)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.app.core.preferences import MealWindow

WeatherCondition = Literal["rainy", "hot", "cool", "pleasant"]


@dataclass(frozen=True)
class WeatherContext:
    condition: WeatherCondition
    temperature_c: float | None
    summary: str
    source: Literal["open-meteo", "cache", "fallback"]


_RAIN_WMO_CODES = frozenset({51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99})


def interpret_wmo_weather(
    *,
    weather_code: int | None,
    temperature_c: float | None,
    source: Literal["open-meteo", "cache", "fallback"] = "open-meteo",
) -> WeatherContext:
    """Classify Open-Meteo WMO code and temperature into a dining condition."""
    if weather_code in _RAIN_WMO_CODES:
        temp_str = f"{temperature_c:.0f}°C, " if temperature_c is not None else ""
        return WeatherContext(
            condition="rainy",
            temperature_c=temperature_c,
            summary=f"{temp_str}rainy weather",
            source=source,
        )
    if temperature_c is not None and temperature_c >= 32.0:
        return WeatherContext(
            condition="hot",
            temperature_c=temperature_c,
            summary=f"{temperature_c:.0f}°C, warm weather",
            source=source,
        )
    if temperature_c is not None and temperature_c <= 20.0:
        return WeatherContext(
            condition="cool",
            temperature_c=temperature_c,
            summary=f"{temperature_c:.0f}°C, cool weather",
            source=source,
        )
    temp_str = f"{temperature_c:.0f}°C, " if temperature_c is not None else ""
    return WeatherContext(
        condition="pleasant",
        temperature_c=temperature_c,
        summary=f"{temp_str}pleasant weather",
        source=source,
    )


def contextual_preference_profile(
    *,
    meal_window: MealWindow,
    condition: WeatherCondition,
) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    """Return (preferred_dish_keywords, preferred_cuisines, reason_label)."""
    if condition == "rainy":
        keywords = ("biryani", "samosa", "masala", "curry", "khichdi", "momos", "noodles")
        cuisines = ("Biryani", "Street Food", "North Indian", "Chinese")
        return keywords, cuisines, f"Cozy {meal_window} pick for rainy weather"
    if condition == "hot":
        keywords = ("salad", "dosa", "idli", "uttapam", "curd", "healthy")
        cuisines = ("Healthy", "South Indian", "Desserts")
        return keywords, cuisines, f"Light & refreshing {meal_window} pick for warm weather"
    if condition == "cool":
        keywords = ("biryani", "butter", "masala", "paratha", "halwa", "gulab")
        cuisines = ("North Indian", "Biryani", "Desserts")
        return keywords, cuisines, f"Warm {meal_window} comfort pick for cool weather"

    if meal_window == "breakfast":
        return (
            ("dosa", "idli", "vada", "uttapam", "paratha"),
            ("South Indian", "Healthy"),
            "Great breakfast pick",
        )
    if meal_window == "snacks":
        return (
            ("samosa", "chaat", "momos", "roll", "brownie"),
            ("Street Food", "Desserts", "Chinese"),
            "Popular evening snack",
        )
    if meal_window == "dinner":
        return (
            ("biryani", "paneer", "dal", "naan", "curry"),
            ("North Indian", "Biryani", "Chinese"),
            "Top dinner pick",
        )
    return (
        ("biryani", "thali", "pulao", "dosa", "salad"),
        ("Biryani", "South Indian", "North Indian"),
        "Top lunch pick",
    )
