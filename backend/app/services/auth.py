"""Authentication, signup/login, session token, and eval-token service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.commerce import CITY_COORDS, lookup_city_coords
from backend.app.core.errors import AppError
from backend.app.core.safety import Diet, SafetyConstraints, normalize_allergens
from backend.app.core.security import (
    generate_raw_token,
    hash_password,
    hash_token,
    verify_password,
)
from backend.app.db.models import Profile, Token, User
from backend.app.schemas.auth import (
    EvalTokenRequest,
    LoginRequest,
    SignupRequest,
    UserProfileOut,
)

# Re-export canonical city-center coordinates used as default delivery point for profiles.
DEFAULT_CITY_COORDS: dict[str, tuple[float, float]] = CITY_COORDS


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    email: str
    city: str
    address: str
    diet: Diet
    allergens: tuple[str, ...]
    default_budget_paise: int
    lat: float | None = None
    lng: float | None = None
    display_name: str | None = None
    is_eval: bool = False

    @property
    def constraints(self) -> SafetyConstraints:
        return SafetyConstraints(diet=self.diet, allergens=self.allergens)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_user_profile_out(user: AuthenticatedUser) -> UserProfileOut:
    return UserProfileOut(
        user_id=user.user_id,
        email=user.email,
        display_name=user.display_name,
        city=user.city,
        address=user.address,
        diet=user.diet,
        allergens=list(user.allergens),
        default_budget_paise=user.default_budget_paise,
        is_eval=user.is_eval,
    )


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
    coords = lookup_city_coords(req.city)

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


def register_user(
    session: Session,
    req: SignupRequest,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> tuple[AuthenticatedUser, str]:
    """Create a registered user + profile + expiring session token (Argon2id + HMAC-SHA256)."""
    settings = get_settings()
    effective_pepper = settings.token_pepper if pepper is None else pepper
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)

    existing = session.scalar(select(User).where(func.lower(User.email) == req.email))
    if existing is not None:
        raise AppError(
            code="REGISTRATION_FAILED",
            message="Unable to create account with the provided details.",
            status_code=409,
            fix_hint="Check your details or log in with an existing account.",
        )

    user_id = str(uuid4())
    profile_id = str(uuid4())
    token_id = str(uuid4())
    raw_token = generate_raw_token()
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    coords = lookup_city_coords(req.city)
    allergens = normalize_allergens(req.allergens)
    display_name = (
        req.display_name.strip() if req.display_name and req.display_name.strip() else None
    )
    address = req.address.strip() if req.address.strip() else f"{req.city} Center"
    expires_at = current + timedelta(seconds=settings.session_ttl_seconds)

    user = User(
        id=user_id,
        email=req.email,
        password_hash=hash_password(req.password),
        is_eval=False,
    )
    profile = Profile(
        id=profile_id,
        user_id=user_id,
        display_name=display_name,
        address=address,
        city=req.city,
        lat=coords[0] if coords else None,
        lng=coords[1] if coords else None,
        diet=req.diet,
        allergens=list(allergens),
        default_budget_paise=req.budget * 100,
    )
    token = Token(
        id=token_id,
        user_id=user_id,
        token_hash=token_hash,
        label="session",
        expires_at=expires_at,
    )

    session.add(user)
    session.add(profile)
    session.add(token)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise AppError(
            code="REGISTRATION_FAILED",
            message="Unable to create account with the provided details.",
            status_code=409,
            fix_hint="Check your details or log in with an existing account.",
        ) from exc

    auth_user = AuthenticatedUser(
        user_id=user_id,
        email=req.email,
        city=req.city,
        address=address,
        diet=req.diet,
        allergens=allergens,
        default_budget_paise=req.budget * 100,
        lat=coords[0] if coords else None,
        lng=coords[1] if coords else None,
        display_name=display_name,
        is_eval=False,
    )
    return auth_user, raw_token


def login_user(
    session: Session,
    req: LoginRequest,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> tuple[AuthenticatedUser, str]:
    """Authenticate email/password with constant-time dummy fallback and generic error."""
    settings = get_settings()
    effective_pepper = settings.token_pepper if pepper is None else pepper
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)

    row = session.execute(
        select(User, Profile)
        .join(Profile, Profile.user_id == User.id)
        .where(func.lower(User.email) == req.email)
    ).first()

    password_ok = verify_password(req.password, row[0].password_hash if row is not None else None)
    if row is None or row[0].is_eval or not password_ok:
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
            status_code=401,
            fix_hint="Check your email and password and try again.",
        )

    user_row, profile_row = row
    diet_val = profile_row.diet
    if diet_val not in ("veg", "jain", "eggetarian", "nonveg"):
        raise AppError(
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
            status_code=401,
        )

    raw_token = generate_raw_token()
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    expires_at = current + timedelta(seconds=settings.session_ttl_seconds)
    session.add(
        Token(
            id=str(uuid4()),
            user_id=user_row.id,
            token_hash=token_hash,
            label="session",
            expires_at=expires_at,
        )
    )
    session.commit()

    auth_user = AuthenticatedUser(
        user_id=user_row.id,
        email=user_row.email,
        city=profile_row.city,
        address=profile_row.address,
        diet=diet_val,
        allergens=normalize_allergens(profile_row.allergens or []),
        default_budget_paise=profile_row.default_budget_paise,
        lat=profile_row.lat,
        lng=profile_row.lng,
        display_name=profile_row.display_name,
        is_eval=user_row.is_eval,
    )
    return auth_user, raw_token


def revoke_session_token(
    session: Session,
    raw_token: str | None,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Mark an active token hash as revoked so it can never be reused."""
    if not raw_token:
        return False
    effective_pepper = get_settings().token_pepper if pepper is None else pepper
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    token_row = session.scalar(
        select(Token).where(Token.token_hash == token_hash, Token.revoked_at.is_(None))
    )
    if token_row is None:
        return False
    token_row.revoked_at = current
    session.commit()
    return True


def resolve_user_from_token(
    session: Session,
    raw_token: str,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> AuthenticatedUser | None:
    """Look up an active, non-expired, non-revoked token hash and return the user."""
    if not raw_token:
        return None
    effective_pepper = get_settings().token_pepper if pepper is None else pepper
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)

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
        lat=profile_row.lat,
        lng=profile_row.lng,
        display_name=profile_row.display_name,
        is_eval=user_row.is_eval,
    )
