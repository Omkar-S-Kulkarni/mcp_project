"""Pure commerce helpers: ETA, open-hours clock, and canonical cart hash (no I/O)."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

ORDER_LIFECYCLE_STAGES: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})
DEFAULT_STAGE_OFFSETS_SECONDS: tuple[int, ...] = (0, 15, 45, 90, 150)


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


def compute_eta_minutes(
    max_prep_minutes: int,
    restaurant_coords: tuple[float, float],
    user_coords: tuple[float, float] | None,
    minutes_per_km: float = 4.0,
    fallback_travel_minutes: int = 10,
) -> int:
    """Compute ETA = max(prep_minutes) + haversine_km * minutes_per_km."""
    if user_coords is None:
        travel = fallback_travel_minutes
    else:
        dist_km = haversine_km(
            restaurant_coords[0], restaurant_coords[1], user_coords[0], user_coords[1]
        )
        travel = round(dist_km * minutes_per_km)
    return max(1, max_prep_minutes + travel)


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
