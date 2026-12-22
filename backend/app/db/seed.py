"""Repeatable, validated seed loader for Twiggy Genie restaurants and dishes."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.orm import Session

from backend.app.db.models import Dish, Restaurant
from backend.app.db.session import get_session_factory

DEFAULT_DATA_DIR = Path("data") / "twiggy_genie_v1"


class RestaurantSeedRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=64)
    cuisine: str = Field(min_length=1, max_length=64)
    description: str
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    rating: float = Field(ge=0.0, le=5.0)
    open_hours: str = Field(pattern=r"^\d{2}:\d{2}-\d{2}:\d{2}$")
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class DishSeedRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=16)
    restaurant_id: str = Field(min_length=1, max_length=16)
    name: str = Field(min_length=1, max_length=200)
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str] | None
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0.0, le=5.0)

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for item in value:
            norm = item.strip().lower()
            if not norm:
                raise ValueError("allergen entry must not be empty")
            if norm not in cleaned:
                cleaned.append(norm)
        return cleaned


@dataclass(frozen=True)
class RowValidationError:
    entity: str
    index: int
    entity_id: str | None
    reason: str


@dataclass
class SeedResult:
    restaurants_total: int = 0
    restaurants_inserted: int = 0
    restaurants_updated: int = 0
    restaurants_invalid: int = 0
    dishes_total: int = 0
    dishes_inserted: int = 0
    dishes_updated: int = 0
    dishes_invalid: int = 0
    errors: list[RowValidationError] = field(default_factory=list)


def _format_validation_error(exc: ValidationError) -> str:
    parts = [f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}" for err in exc.errors()]
    return "; ".join(parts)


def seed_records(
    session: Session,
    restaurants_raw: list[dict[str, Any]],
    dishes_raw: list[dict[str, Any]],
    *,
    strict: bool = False,
) -> SeedResult:
    """Validate and idempotently upsert restaurants and dishes (prices stored in paise)."""
    result = SeedResult(
        restaurants_total=len(restaurants_raw),
        dishes_total=len(dishes_raw),
    )

    valid_restaurants: list[RestaurantSeedRow] = []
    seen_restaurant_ids: set[str] = set()
    for idx, raw in enumerate(restaurants_raw):
        raw_id = str(raw.get("id")) if isinstance(raw, dict) and raw.get("id") is not None else None
        try:
            row = RestaurantSeedRow.model_validate(raw)
        except ValidationError as exc:
            result.restaurants_invalid += 1
            result.errors.append(
                RowValidationError("restaurant", idx, raw_id, _format_validation_error(exc))
            )
            continue
        if row.id in seen_restaurant_ids:
            result.restaurants_invalid += 1
            result.errors.append(
                RowValidationError("restaurant", idx, row.id, f"duplicate restaurant id '{row.id}'")
            )
            continue
        seen_restaurant_ids.add(row.id)
        valid_restaurants.append(row)

    known_restaurant_ids = set(seen_restaurant_ids)
    # Include already-persisted restaurants so dish-only incremental seeds remain valid.
    for existing_id in session.query(Restaurant.id).all():
        known_restaurant_ids.add(existing_id[0])

    valid_dishes: list[DishSeedRow] = []
    seen_dish_ids: set[str] = set()
    for idx, raw in enumerate(dishes_raw):
        raw_id = str(raw.get("id")) if isinstance(raw, dict) and raw.get("id") is not None else None
        try:
            row = DishSeedRow.model_validate(raw)
        except ValidationError as exc:
            result.dishes_invalid += 1
            result.errors.append(
                RowValidationError("dish", idx, raw_id, _format_validation_error(exc))
            )
            continue
        if row.id in seen_dish_ids:
            result.dishes_invalid += 1
            result.errors.append(
                RowValidationError("dish", idx, row.id, f"duplicate dish id '{row.id}'")
            )
            continue
        if row.restaurant_id not in known_restaurant_ids:
            result.dishes_invalid += 1
            result.errors.append(
                RowValidationError(
                    "dish",
                    idx,
                    row.id,
                    f"unknown restaurant_id '{row.restaurant_id}'",
                )
            )
            continue
        seen_dish_ids.add(row.id)
        valid_dishes.append(row)

    if strict and result.errors:
        return result

    existing_restaurants = {
        r.id: r
        for r in session.query(Restaurant).filter(Restaurant.id.in_(seen_restaurant_ids)).all()
    }
    for row in valid_restaurants:
        existing = existing_restaurants.get(row.id)
        if existing is None:
            session.add(
                Restaurant(
                    id=row.id,
                    name=row.name,
                    city=row.city,
                    cuisine=row.cuisine,
                    description=row.description,
                    lat=row.lat,
                    lng=row.lng,
                    rating=row.rating,
                    open_hours=row.open_hours,
                    is_open=row.is_open,
                    price_band=row.price_band,
                )
            )
            result.restaurants_inserted += 1
        else:
            existing.name = row.name
            existing.city = row.city
            existing.cuisine = row.cuisine
            existing.description = row.description
            existing.lat = row.lat
            existing.lng = row.lng
            existing.rating = row.rating
            existing.open_hours = row.open_hours
            existing.is_open = row.is_open
            existing.price_band = row.price_band
            result.restaurants_updated += 1

    # Flush restaurants first so foreign keys exist for newly added dishes.
    session.flush()

    existing_dishes = {
        d.id: d for d in session.query(Dish).filter(Dish.id.in_(seen_dish_ids)).all()
    }
    for row in valid_dishes:
        price_paise = row.price * 100
        existing = existing_dishes.get(row.id)
        if existing is None:
            session.add(
                Dish(
                    id=row.id,
                    restaurant_id=row.restaurant_id,
                    name=row.name,
                    veg_type=row.veg_type,
                    jain_friendly=row.jain_friendly,
                    spice_level=row.spice_level,
                    allergens=row.allergens,
                    price_paise=price_paise,
                    prep_minutes=row.prep_minutes,
                    rating=row.rating,
                )
            )
            result.dishes_inserted += 1
        else:
            existing.restaurant_id = row.restaurant_id
            existing.name = row.name
            existing.veg_type = row.veg_type
            existing.jain_friendly = row.jain_friendly
            existing.spice_level = row.spice_level
            existing.allergens = row.allergens
            existing.price_paise = price_paise
            existing.prep_minutes = row.prep_minutes
            existing.rating = row.rating
            result.dishes_updated += 1

    session.commit()
    from backend.app.services.restaurants import _get_catalog_snapshot, clear_catalog_cache

    clear_catalog_cache()
    _get_catalog_snapshot(session)
    return result


def seed_from_dir(
    session: Session,
    data_dir: Path = DEFAULT_DATA_DIR,
    *,
    strict: bool = False,
) -> SeedResult:
    restaurants_raw = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes_raw = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    if not isinstance(restaurants_raw, list) or not isinstance(dishes_raw, list):
        raise ValueError("Expected JSON arrays in restaurants.json and dishes.json")
    return seed_records(session, restaurants_raw, dishes_raw, strict=strict)


def format_seed_result(result: SeedResult) -> str:
    lines = [
        f"Restaurants: total={result.restaurants_total}, inserted={result.restaurants_inserted}, "
        f"updated={result.restaurants_updated}, invalid={result.restaurants_invalid}",
        f"Dishes: total={result.dishes_total}, inserted={result.dishes_inserted}, "
        f"updated={result.dishes_updated}, invalid={result.dishes_invalid}",
    ]
    if result.errors:
        lines.append(f"Validation errors ({len(result.errors)}):")
        for err in result.errors:
            lines.append(f"  - [{err.entity} #{err.index} id={err.entity_id}] {err.reason}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie database idempotently.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Abort without committing if any row fails validation.",
    )
    args = parser.parse_args(argv)

    session = get_session_factory()()
    try:
        result = seed_from_dir(session, args.data_dir, strict=args.strict)
    finally:
        session.close()

    print(format_seed_result(result))
    if args.strict and result.errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
