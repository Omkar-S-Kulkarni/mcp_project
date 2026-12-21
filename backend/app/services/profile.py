"""Profile onboarding/editing and personal MCP token lifecycle service."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.commerce import lookup_city_coords
from backend.app.core.errors import AppError
from backend.app.core.safety import Diet, normalize_allergens
from backend.app.core.security import generate_raw_token, hash_token
from backend.app.db.models import Confirmation, Profile, Token, User
from backend.app.schemas.profile import (
    McpClientConfigsOut,
    McpTokenCreateRequest,
    McpTokenCreateResponse,
    McpTokenMetaOut,
    ProfileOut,
    ProfileUpdateRequest,
    ProfileUpdateResponse,
)
from backend.app.services.auth import AuthenticatedUser


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _load_user_and_profile(session: Session, user_id: str) -> tuple[User, Profile]:
    row = session.execute(
        select(User, Profile).join(Profile, Profile.user_id == User.id).where(User.id == user_id)
    ).first()
    if row is None:
        raise AppError(
            code="NOT_FOUND",
            message="User profile not found.",
            status_code=404,
        )
    return row[0], row[1]


def _to_profile_out(user_row: User, profile_row: Profile) -> ProfileOut:
    diet_val: Diet = (
        profile_row.diet if profile_row.diet in ("veg", "jain", "eggetarian", "nonveg") else "veg"  # type: ignore[assignment]
    )
    return ProfileOut(
        user_id=user_row.id,
        email=user_row.email,
        display_name=profile_row.display_name,
        address=profile_row.address,
        city=profile_row.city,
        lat=profile_row.lat,
        lng=profile_row.lng,
        diet=diet_val,
        allergens=list(normalize_allergens(profile_row.allergens or [])),
        default_budget_rupees=profile_row.default_budget_paise // 100,
        default_budget_paise=profile_row.default_budget_paise,
        is_eval=user_row.is_eval,
    )


def get_profile(session: Session, user: AuthenticatedUser) -> ProfileOut:
    user_row, profile_row = _load_user_and_profile(session, user.user_id)
    return _to_profile_out(user_row, profile_row)


def update_profile(
    session: Session,
    user: AuthenticatedUser,
    req: ProfileUpdateRequest,
    *,
    now: datetime | None = None,
) -> ProfileUpdateResponse:
    """Update profile fields and invalidate any open previews if diet or allergens changed."""
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    if (req.lat is None) != (req.lng is None):
        raise AppError(
            code="INVALID_COORDS",
            message="Both lat and lng must be provided together.",
            status_code=400,
            fix_hint="Provide both lat and lng or omit both to use city coordinates.",
        )

    user_row, profile_row = _load_user_and_profile(session, user.user_id)
    old_diet = profile_row.diet
    old_allergens = set(normalize_allergens(profile_row.allergens or []))

    fields_set = req.model_fields_set
    if "display_name" in fields_set:
        profile_row.display_name = (
            req.display_name.strip() if req.display_name and req.display_name.strip() else None
        )
    if "address" in fields_set and req.address is not None:
        profile_row.address = req.address.strip()

    city_changed = False
    if "city" in fields_set and req.city is not None:
        city_changed = req.city.strip().lower() != profile_row.city.strip().lower()
        profile_row.city = req.city.strip()
        if not profile_row.address.strip():
            profile_row.address = f"{profile_row.city} Center"

    if req.lat is not None and req.lng is not None:
        profile_row.lat = req.lat
        profile_row.lng = req.lng
    elif city_changed:
        coords = lookup_city_coords(profile_row.city)
        profile_row.lat = coords[0] if coords else None
        profile_row.lng = coords[1] if coords else None

    if req.diet is not None:
        profile_row.diet = req.diet
    if req.allergens is not None:
        profile_row.allergens = list(normalize_allergens(req.allergens))
    if req.default_budget_rupees is not None:
        profile_row.default_budget_paise = req.default_budget_rupees * 100

    new_allergens = set(normalize_allergens(profile_row.allergens or []))
    safety_changed = (profile_row.diet != old_diet) or (new_allergens != old_allergens)

    invalidated_previews = 0
    if safety_changed:
        dialect_name = session.get_bind().dialect.name
        compare_now = current.replace(tzinfo=None) if dialect_name == "sqlite" else current
        inv = session.execute(
            update(Confirmation)
            .where(
                Confirmation.user_id == user.user_id,
                Confirmation.used_at.is_(None),
                Confirmation.expires_at > compare_now,
            )
            .values(expires_at=compare_now)
            .execution_options(synchronize_session=False)
        )
        invalidated_previews = int(inv.rowcount or 0)  # type: ignore[attr-defined]

    session.commit()
    session.refresh(profile_row)
    return ProfileUpdateResponse(
        profile=_to_profile_out(user_row, profile_row),
        safety_constraints_changed=safety_changed,
        invalidated_previews=invalidated_previews,
    )


def _to_token_meta(token_row: Token, now: datetime) -> McpTokenMetaOut:
    expires_at = _ensure_utc(token_row.expires_at) if token_row.expires_at else None
    revoked_at = _ensure_utc(token_row.revoked_at) if token_row.revoked_at else None
    active = revoked_at is None and (expires_at is None or expires_at > now)
    return McpTokenMetaOut(
        id=token_row.id,
        label=token_row.label or "mcp-client",
        created_at=_ensure_utc(token_row.created_at),
        expires_at=expires_at,
        revoked_at=revoked_at,
        active=active,
    )


def create_mcp_token(
    session: Session,
    user: AuthenticatedUser,
    req: McpTokenCreateRequest,
    *,
    pepper: str | None = None,
    now: datetime | None = None,
) -> McpTokenCreateResponse:
    """Create a new personal MCP bearer token; return the plaintext value ONCE."""
    effective_pepper = get_settings().token_pepper if pepper is None else pepper
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)

    raw_token = generate_raw_token()
    token_hash = hash_token(raw_token, pepper=effective_pepper)
    label = req.label.strip()
    if label.lower() == "session":
        label = "mcp-session"
    expires_at = (
        current + timedelta(days=req.expires_in_days) if req.expires_in_days is not None else None
    )

    row = Token(
        id=str(uuid4()),
        user_id=user.user_id,
        token_hash=token_hash,
        label=label,
        expires_at=expires_at,
        revoked_at=None,
        created_at=current,
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    return McpTokenCreateResponse(
        token_meta=_to_token_meta(row, current),
        token=raw_token,
        token_prefix=raw_token[:8],
    )


def list_mcp_tokens(
    session: Session,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> list[McpTokenMetaOut]:
    """List personal/MCP token metadata (never returns raw tokens or hashes)."""
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    rows = session.scalars(
        select(Token)
        .where(Token.user_id == user.user_id, Token.label != "session")
        .order_by(Token.created_at.desc())
    ).all()
    return [_to_token_meta(r, current) for r in rows]


def revoke_mcp_token(
    session: Session,
    user: AuthenticatedUser,
    token_id: str,
    *,
    now: datetime | None = None,
) -> McpTokenMetaOut:
    """Revoke one of the authenticated user's MCP tokens immediately."""
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    row = session.scalar(
        select(Token).where(
            Token.id == token_id, Token.user_id == user.user_id, Token.label != "session"
        )
    )
    if row is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Token '{token_id}' not found.",
            status_code=404,
            fix_hint="List your tokens via GET /api/tokens.",
        )
    if row.revoked_at is None:
        row.revoked_at = current
        session.commit()
        session.refresh(row)
    return _to_token_meta(row, current)


def build_client_configs(mcp_url: str, *, token: str = "<YOUR_MCP_TOKEN>") -> McpClientConfigsOut:
    """Return copy-pasteable configs for Cursor, Claude Desktop, MCP Inspector, and curl."""
    cursor_cfg = {
        "mcpServers": {
            "twiggy-genie": {
                "type": "http",
                "url": mcp_url,
                "headers": {"Authorization": f"Bearer {token}"},
            }
        }
    }
    claude_args = [
        "-y",
        "mcp-remote",
        mcp_url,
        "--header",
        "Authorization:${AUTH_HEADER}",
    ]
    if mcp_url.startswith("http://"):
        claude_args.append("--allow-http")
    claude_cfg = {
        "mcpServers": {
            "twiggy-genie": {
                "command": "npx",
                "args": claude_args,
                "env": {
                    "AUTH_HEADER": f"Bearer {token}",
                },
            }
        }
    }
    inspector_cmd = (
        f'npx -y @modelcontextprotocol/inspector --cli "{mcp_url}" --transport http '
        f'--header "Authorization: Bearer {token}" --method tools/list'
    )
    curl_cmd = (
        f'curl -X POST "{mcp_url}" '
        f'-H "Authorization: Bearer {token}" '
        '-H "Content-Type: application/json" '
        '-H "Accept: application/json, text/event-stream" '
        '-d \'{"jsonrpc":"2.0","method":"initialize","params":'
        '{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":'
        '{"name":"curl","version":"1.0"}},"id":1}\''
    )
    return McpClientConfigsOut(
        mcp_url=mcp_url,
        cursor_json=json.dumps(cursor_cfg, indent=2),
        claude_desktop_json=json.dumps(claude_cfg, indent=2),
        inspector_command=inspector_cmd,
        curl_command=curl_cmd,
    )
