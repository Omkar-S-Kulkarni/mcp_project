"""FastAPI routes for Genie chat and explicit Confirm button unlock."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.agent.service import confirm_chat_order, run_chat_turn
from backend.app.api.auth import get_current_user
from backend.app.schemas.chat import ChatRequest, ChatResponse, ConfirmOrderRequest
from backend.app.services.auth import AuthenticatedUser

router = APIRouter(tags=["chat"])
_bearer_scheme = HTTPBearer(auto_error=False)


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    body: ChatRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> ChatResponse:
    token = credentials.credentials if credentials else ""
    return await run_chat_turn(
        user=user,
        bearer_token=token,
        message=body.message,
        session_id=body.session_id,
    )


@router.post("/chat/confirm", response_model=ChatResponse)
async def chat_confirm_endpoint(
    body: ConfirmOrderRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> ChatResponse:
    token = credentials.credentials if credentials else ""
    return await confirm_chat_order(
        user=user,
        bearer_token=token,
        session_id=body.session_id,
        confirmed=body.confirmed,
        confirm_high_value=body.confirm_high_value,
    )
