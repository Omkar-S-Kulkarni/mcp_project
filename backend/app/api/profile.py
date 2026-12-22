"""FastAPI routes for profile onboarding/editing and personal MCP token management."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.db.session import get_db
from backend.app.schemas.profile import (
    ContextualSuggestionsOut,
    McpClientConfigsOut,
    McpTokenCreateRequest,
    McpTokenCreateResponse,
    McpTokenMetaOut,
    PreferenceMemoryClearOut,
    PreferenceMemoryOut,
    ProfileOut,
    ProfileUpdateRequest,
    ProfileUpdateResponse,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.preferences import clear_usual_preference, get_usual_preference
from backend.app.services.profile import (
    build_client_configs,
    create_mcp_token,
    get_profile,
    list_mcp_tokens,
    revoke_mcp_token,
    update_profile,
)
from backend.app.services.weather import get_contextual_suggestions

router = APIRouter(tags=["profile", "tokens"])


@router.get("/api/profile", response_model=ProfileOut)
def read_profile(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ProfileOut:
    return get_profile(db, user)


@router.patch("/api/profile", response_model=ProfileUpdateResponse)
def patch_profile(
    body: ProfileUpdateRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> ProfileUpdateResponse:
    return update_profile(db, user, body, now=clock())


@router.put("/api/profile", response_model=ProfileUpdateResponse)
def put_profile(
    body: ProfileUpdateRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> ProfileUpdateResponse:
    return update_profile(db, user, body, now=clock())


@router.get("/api/tokens", response_model=list[McpTokenMetaOut])
def read_tokens(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> list[McpTokenMetaOut]:
    return list_mcp_tokens(db, user, now=clock())


@router.post(
    "/api/tokens",
    response_model=McpTokenCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def issue_mcp_token(
    body: McpTokenCreateRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> McpTokenCreateResponse:
    return create_mcp_token(db, user, body, now=clock())


@router.delete("/api/tokens/{token_id}", response_model=McpTokenMetaOut)
def delete_mcp_token(
    token_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> McpTokenMetaOut:
    return revoke_mcp_token(db, user, token_id, now=clock())


@router.post("/api/tokens/{token_id}/revoke", response_model=McpTokenMetaOut)
def post_revoke_mcp_token(
    token_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> McpTokenMetaOut:
    return revoke_mcp_token(db, user, token_id, now=clock())


@router.get("/api/tokens/client-config", response_model=McpClientConfigsOut)
def read_client_configs(
    request: Request,
    _user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> McpClientConfigsOut:
    base = str(request.base_url).rstrip("/")
    return build_client_configs(f"{base}/mcp")


@router.get("/api/profile/preferences", response_model=PreferenceMemoryOut)
def read_preference_memory(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> PreferenceMemoryOut:
    return get_usual_preference(db, user, now=clock())


@router.delete("/api/profile/preferences", response_model=PreferenceMemoryClearOut)
def delete_preference_memory(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> PreferenceMemoryClearOut:
    return clear_usual_preference(db, user, now=clock())


@router.post("/api/profile/preferences/clear", response_model=PreferenceMemoryClearOut)
def post_clear_preference_memory(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> PreferenceMemoryClearOut:
    return clear_usual_preference(db, user, now=clock())


@router.get("/api/suggestions", response_model=ContextualSuggestionsOut)
def read_contextual_suggestions(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> ContextualSuggestionsOut:
    return get_contextual_suggestions(db, user, now=clock())
