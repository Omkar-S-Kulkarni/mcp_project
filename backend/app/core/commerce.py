"""Pure commerce helpers: ETA, open-hours clock, and canonical cart hash (no I/O)."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

# Canonical city-center coordinates for the 6 dataset cities.
CITY_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "chennai": (13.0827, 80.2707),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "mumbai": (19.0760, 72.8777),
    "pune": (18.5204, 73.8567),
}
SUPPORTED_CITY_NAMES: tuple[str, ...] = (
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
)

LocationSource = Literal["request_coords", "profile_coords", "city_center", "fallback"]


@dataclass(frozen=True)
class ResolvedLocation:
    coords: tuple[float, float] | None
    source: LocationSource
    label: str


@dataclass(frozen=True)
class EtaBreakdown:
    eta_minutes: int
    prep_minutes: int
    distance_km: float | None
    minutes_per_km: float
    travel_minutes: int
    location_source: LocationSource
    location_label: str
    summary: str


def lookup_city_coords(city: str | None) -> tuple[float, float] | None:
    """Return canonical city-center (lat, lng) for a supported city, or None."""
    if not city or not city.strip():
        return None
    return CITY_COORDS.get(city.strip().lower())


def unknown_city_message(city: str) -> str:
    """Return a clear, user-facing message for an unsupported city."""
    return f"Unknown city '{city.strip()}'. Supported cities: {', '.join(SUPPORTED_CITY_NAMES)}."


def resolve_user_location(
    *,
    explicit_coords: tuple[float, float] | None = None,
    profile_coords: tuple[float, float] | None = None,
    profile_city: str | None = None,
    target_city: str | None = None,
) -> ResolvedLocation:
    """Resolve delivery/reference location from explicit coords, profile, or city center."""
    if explicit_coords is not None:
        lat, lng = explicit_coords
        return ResolvedLocation(
            coords=(lat, lng),
            source="request_coords",
            label=f"coordinates ({lat:.4f}, {lng:.4f})",
        )

    cleaned_target = target_city.strip() if target_city and target_city.strip() else None
    cleaned_profile_city = profile_city.strip() if profile_city and profile_city.strip() else None

    # If searching a different city than the user's profile city, use that city's center
    # so ETAs remain meaningful rather than measuring inter-city distance.
    if (
        cleaned_target is not None
        and cleaned_profile_city is not None
        and cleaned_target.lower() != cleaned_profile_city.lower()
    ):
        target_coords = lookup_city_coords(cleaned_target)
        if target_coords is not None:
            return ResolvedLocation(
                coords=target_coords,
                source="city_center",
                label=f"{cleaned_target} center",
            )
        return ResolvedLocation(
            coords=None,
            source="fallback",
            label=f"unknown city '{cleaned_target}'",
        )

    if profile_coords is not None:
        label = (
            f"{cleaned_profile_city} profile location"
            if cleaned_profile_city
            else "profile location"
        )
        return ResolvedLocation(
            coords=profile_coords,
            source="profile_coords",
            label=label,
        )

    fallback_city = cleaned_target or cleaned_profile_city
    if fallback_city is not None:
        city_coords = lookup_city_coords(fallback_city)
        if city_coords is not None:
            return ResolvedLocation(
                coords=city_coords,
                source="city_center",
                label=f"{fallback_city} center",
            )
        return ResolvedLocation(
            coords=None,
            source="fallback",
            label=f"unknown city '{fallback_city}'",
        )

    return ResolvedLocation(
        coords=None,
        source="fallback",
        label="fallback estimate (no location)",
    )


ORDER_LIFECYCLE_STAGES: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})
TERMINAL_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})
DEFAULT_STAGE_OFFSETS_SECONDS: tuple[int, ...] = (0, 15, 45, 90, 150)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "PLACED": frozenset({"ACCEPTED", "CANCELLED"}),
    "ACCEPTED": frozenset({"PREPARING", "CANCELLED"}),
    "PREPARING": frozenset({"OUT_FOR_DELIVERY"}),
    "OUT_FOR_DELIVERY": frozenset({"DELIVERED"}),
    "DELIVERED": frozenset(),
    "CANCELLED": frozenset(),
}

_STAGE_INDEX: dict[str, int] = {stage: idx for idx, stage in enumerate(ORDER_LIFECYCLE_STAGES)}


def is_legal_transition(current_status: str, target_status: str) -> bool:
    """Return True iff transitioning current_status -> target_status is allowed."""
    return target_status in ALLOWED_TRANSITIONS.get(current_status, frozenset())


def stage_index(status: str) -> int:
    """Return ordinal position of a forward lifecycle stage, or -1 if non-linear."""
    return _STAGE_INDEX.get(status, -1)


def next_lifecycle_stage(current_status: str) -> str | None:
    """Return the next forward lifecycle stage, or None for terminal/unknown states."""
    idx = _STAGE_INDEX.get(current_status)
    if idx is None or idx + 1 >= len(ORDER_LIFECYCLE_STAGES):
        return None
    return ORDER_LIFECYCLE_STAGES[idx + 1]


def compute_remaining_eta_minutes(
    *,
    eta_minutes: int,
    status: str,
    placed_at: datetime,
    now: datetime,
) -> int:
    """Compute remaining delivery ETA in whole minutes based on elapsed time and status."""
    if status in TERMINAL_STATUSES:
        return 0
    start = placed_at if placed_at.tzinfo is not None else placed_at.replace(tzinfo=UTC)
    current = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    elapsed_minutes = max(0.0, (current - start).total_seconds()) / 60.0
    remaining = math.ceil(eta_minutes - elapsed_minutes)
    return max(1, min(eta_minutes, remaining))


def parse_stage_offsets(raw: str) -> tuple[int, ...]:
    """Parse comma-separated non-negative elapsed seconds for the 5 lifecycle stages."""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) != len(ORDER_LIFECYCLE_STAGES):
        return DEFAULT_STAGE_OFFSETS_SECONDS
    try:
        offsets = tuple(int(p) for p in parts)
    except ValueError:
        return DEFAULT_STAGE_OFFSETS_SECONDS
    if any(val < 0 for val in offsets):
        return DEFAULT_STAGE_OFFSETS_SECONDS
    return offsets


def simulated_order_events(
    *,
    placed_at: datetime,
    now: datetime,
    stage_offsets_seconds: Sequence[int] = DEFAULT_STAGE_OFFSETS_SECONDS,
) -> list[tuple[str, datetime]]:
    """Compute lifecycle stages reached by elapsed time since placed_at."""
    start = placed_at if placed_at.tzinfo is not None else placed_at.replace(tzinfo=UTC)
    current = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    elapsed = max(0.0, (current - start).total_seconds())
    reached: list[tuple[str, datetime]] = []
    for stage, offset in zip(ORDER_LIFECYCLE_STAGES, stage_offsets_seconds, strict=True):
        if elapsed >= offset:
            reached.append((stage, start + timedelta(seconds=offset)))
    if not reached:
        reached.append(("PLACED", start))
    return reached


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two lat/lng points in kilometres."""
    earth_radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_km * c


def compute_eta_breakdown(
    max_prep_minutes: int,
    restaurant_coords: tuple[float, float],
    user_coords: tuple[float, float] | None,
    minutes_per_km: float = 4.0,
    fallback_travel_minutes: int = 10,
    location_source: LocationSource | None = None,
    location_label: str | None = None,
) -> EtaBreakdown:
    """Compute ETA = max(prep_minutes) + round(haversine_km * minutes_per_km) with breakdown."""
    if user_coords is None:
        dist_km: float | None = None
        travel = fallback_travel_minutes
        source: LocationSource = location_source or "fallback"
        label = location_label or "fallback estimate (no location)"
        eta = max(1, max_prep_minutes + travel)
        summary = f"{max_prep_minutes}m prep + {travel}m fallback travel = {eta}m ({label})"
    else:
        raw_dist = haversine_km(
            restaurant_coords[0], restaurant_coords[1], user_coords[0], user_coords[1]
        )
        dist_km = round(raw_dist, 2)
        travel = round(raw_dist * minutes_per_km)
        source = location_source or "profile_coords"
        label = location_label or "user location"
        eta = max(1, max_prep_minutes + travel)
        summary = (
            f"{max_prep_minutes}m prep + {travel}m travel "
            f"({dist_km:.2f} km x {minutes_per_km:g} min/km) = {eta}m"
        )
    return EtaBreakdown(
        eta_minutes=eta,
        prep_minutes=max_prep_minutes,
        distance_km=dist_km,
        minutes_per_km=minutes_per_km,
        travel_minutes=travel,
        location_source=source,
        location_label=label,
        summary=summary,
    )


def compute_eta_minutes(
    max_prep_minutes: int,
    restaurant_coords: tuple[float, float],
    user_coords: tuple[float, float] | None,
    minutes_per_km: float = 4.0,
    fallback_travel_minutes: int = 10,
) -> int:
    """Compute ETA = max(prep_minutes) + haversine_km * minutes_per_km."""
    return compute_eta_breakdown(
        max_prep_minutes=max_prep_minutes,
        restaurant_coords=restaurant_coords,
        user_coords=user_coords,
        minutes_per_km=minutes_per_km,
        fallback_travel_minutes=fallback_travel_minutes,
    ).eta_minutes


def _parse_hhmm(value: str) -> time:
    hour_str, minute_str = value.strip().split(":", 1)
    return time(hour=int(hour_str), minute=int(minute_str))


def is_restaurant_open_now(
    *,
    is_open_flag: bool,
    open_hours: str,
    now: datetime,
    timezone_name: str = "Asia/Kolkata",
) -> tuple[bool, str]:
    """Check both the explicit is_open flag and open_hours (handles overnight ranges)."""
    if not is_open_flag:
        return False, "Restaurant is marked closed."

    parts = open_hours.split("-")
    if len(parts) != 2:
        return False, f"Invalid opening hours format '{open_hours}'."

    try:
        start_t = _parse_hhmm(parts[0])
        end_t = _parse_hhmm(parts[1])
    except (ValueError, IndexError):
        return False, f"Unparseable opening hours '{open_hours}'."

    tz = ZoneInfo(timezone_name)
    aware_now = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    local_t = aware_now.astimezone(tz).time()

    if start_t == end_t:
        # 24-hour window.
        return True, f"Open 24 hours ({open_hours})."
    if start_t < end_t:
        is_in_window = start_t <= local_t < end_t
    else:
        # Overnight range, e.g., 18:00-02:00.
        is_in_window = local_t >= start_t or local_t < end_t

    if is_in_window:
        return True, f"Open ({open_hours} {timezone_name})."
    return (
        False,
        f"Closed now ({local_t.strftime('%H:%M')} {timezone_name}); open hours are {open_hours}.",
    )


def compute_cart_hash(
    *,
    user_id: str,
    restaurant_id: str,
    items: Sequence[tuple[str, int, int]],
    delivery_address: str,
    delivery_fee_paise: int = 0,
) -> str:
    """Compute a deterministic SHA-256 hash over user, restaurant, items/prices, and address."""
    canonical_items = sorted(
        [
            (str(dish_id), int(qty), int(unit_price_paise))
            for dish_id, qty, unit_price_paise in items
        ]
    )
    payload = {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "items": canonical_items,
        "delivery_address": " ".join(delivery_address.strip().lower().split()),
        "delivery_fee_paise": int(delivery_fee_paise),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
