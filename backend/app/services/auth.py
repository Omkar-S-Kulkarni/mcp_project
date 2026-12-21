"""Authentication and eval-token service (stores only hashed tokens)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.safety import Diet, SafetyConstraints, normalize_allergens
from backend.app.core.security import generate_raw_token, hash_token
from backend.app.db.models import Profile, Token, User
from backend.app.schemas.auth import EvalTokenRequest

# Approximate city-center coordinates used as default delivery point for eval profiles.
DEFAULT_CITY_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "chennai": (13.0827, 80.2707),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "mumbai": (19.0760, 72.8777),
    "pune": (18.5204, 73.8567),
}


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    email: str
    city: str
    address: str
    diet: Diet
    allergens: tuple[str, ...]
    default_budget_paise: int

    @property
    def constraints(self) -> SafetyConstraints:
        return SafetyConstraints(diet=self.diet, allergens=self.allergens)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def create_eval_user_and_token(
    session: Session,
    req: EvalTokenRequest,
    *,
    pepper: str | None = None,
) -> str:
    """Create a fresh eval user + profile + hashed token and return the raw bearer token."""
    effective_pepper = get_settings().token_pepper if pepper is None else pepper
    user_id = str(uuid4())
    profile_id = str(uuid4())
    token_id = str(uuid4())
    raw_token = generate_raw_token()
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    coords = DEFAULT_CITY_COORDS.get(req.city.lower())

    user = User(
        id=user_id,
        email=f"eval-{user_id}@twiggy.local",
        password_hash=None,
        is_eval=True,
    )
    profile = Profile(
        id=profile_id,
        user_id=user_id,
        display_name="Eval User",
        address=f"{req.city} Center",
        city=req.city,
        lat=coords[0] if coords else None,
        lng=coords[1] if coords else None,
        diet=req.diet,
        allergens=list(normalize_allergens(req.allergens)),
        default_budget_paise=req.budget * 100,
    )
    token = Token(
        id=token_id,
        user_id=user_id,
        token_hash=token_hash,
        label="eval",
    )

    session.add(user)
    session.add(profile)
    session.add(token)
    session.commit()
    return raw_token


def resolve_user_from_token(
    session: Session,
    raw_token: str,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> AuthenticatedUser | None:
    """Look up an active, non-expired, non-revoked bearer token hash and return the user."""
    if not raw_token:
        return None
    effective_pepper = get_settings().token_pepper if pepper is None else pepper
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    current = now or datetime.now(UTC)

    row = session.execute(
        select(Token, User, Profile)
        .join(User, Token.user_id == User.id)
        .join(Profile, Profile.user_id == User.id)
        .where(Token.token_hash == token_hash)
    ).first()
    if row is None:
        return None

    token_row, user_row, profile_row = row
    if token_row.revoked_at is not None:
        return None
    if token_row.expires_at is not None and _ensure_utc(token_row.expires_at) <= current:
        return None

    diet_val = profile_row.diet
    if diet_val not in ("veg", "jain", "eggetarian", "nonveg"):
        return None

    return AuthenticatedUser(
        user_id=user_row.id,
        email=user_row.email,
        city=profile_row.city,
        address=profile_row.address,
        diet=diet_val,
        allergens=normalize_allergens(profile_row.allergens or []),
        default_budget_paise=profile_row.default_budget_paise,
    )
