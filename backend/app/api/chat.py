"""FastAPI routes for Genie chat and explicit Confirm button unlock."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.agent.service import confirm_chat_order, run_chat_turn, stream_chat_turn
from backend.app.api.auth import SESSION_COOKIE_NAME, get_current_user
from backend.app.api.clock import get_clock
from backend.app.db.checkpointer import SqlAlchemyCheckpointSaver
from backend.app.db.session import get_db, get_session_factory
from backend.app.schemas.chat import ChatRequest, ChatResponse, ConfirmOrderRequest
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.chat_history import (
    append_chat_message,
    ensure_chat_session,
    get_user_chat_session_detail,
    list_user_chat_sessions,
    update_chat_session_constraints,
)
from backend.app.services.preferences import get_usual_preference

router = APIRouter(tags=["chat"])
_bearer_scheme = HTTPBearer(auto_error=False)


def _get_checkpointer() -> SqlAlchemyCheckpointSaver:
    return SqlAlchemyCheckpointSaver(get_session_factory())


def _extract_mcp_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    if credentials and credentials.credentials:
        return credentials.credentials
    return request.cookies.get(SESSION_COOKIE_NAME) or ""


def _build_usual_hint(db: Session, user: AuthenticatedUser, now: datetime) -> str | None:
    pref = get_usual_preference(db, user, now=now)
    if not pref.has_usual or pref.suggestion is None:
        return None
    s = pref.suggestion
    items_desc = ", ".join(
        f"{it.quantity}x {it.dish_name} (dish_id={it.dish_id})" for it in s.items
    )
    return (
        f"{s.restaurant_name} (restaurant_id={s.restaurant_id}) [{s.meal_window}]: "
        f"{items_desc} — never auto-order; only add_to_cart + preview_order if user asks"
    )


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    body: ChatRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> ChatResponse:
    token = _extract_mcp_token(request, credentials)
    sid = body.session_id.strip() if body.session_id and body.session_id.strip() else str(uuid4())
    ensure_chat_session(db, user, session_id=sid, title_hint=body.message)
    append_chat_message(db, session_id=sid, role="user", content=body.message)
    usual_hint = _build_usual_hint(db, user, clock())

    resp = await run_chat_turn(
        user=user,
        bearer_token=token,
        message=body.message,
        session_id=sid,
        checkpointer=_get_checkpointer(),
        usual_hint=usual_hint,
    )
    append_chat_message(
        db,
        session_id=sid,
        role="assistant",
        content=resp.reply,
        tool_trace=[t.model_dump() for t in resp.tool_trace],
    )
    if resp.extracted_constraints:
        update_chat_session_constraints(
            db,
            session_id=sid,
            session_constraints=resp.extracted_constraints,
        )
    return resp


@router.post("/chat/stream")
async def chat_stream_endpoint(
    body: ChatRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> StreamingResponse:
    token = _extract_mcp_token(request, credentials)
    sid = body.session_id.strip() if body.session_id and body.session_id.strip() else str(uuid4())
    ensure_chat_session(db, user, session_id=sid, title_hint=body.message)
    append_chat_message(db, session_id=sid, role="user", content=body.message)
    usual_hint = _build_usual_hint(db, user, clock())
    db.commit()

    async def event_generator() -> AsyncIterator[str]:
        try:
            async for event_name, payload in stream_chat_turn(
                user=user,
                bearer_token=token,
                message=body.message,
                session_id=sid,
                checkpointer=_get_checkpointer(),
                usual_hint=usual_hint,
            ):
                if await request.is_disconnected():
                    break
                if event_name == "done":
                    with get_session_factory()() as persist_db:
                        append_chat_message(
                            persist_db,
                            session_id=sid,
                            role="assistant",
                            content=str(payload.get("reply") or ""),
                            tool_trace=list(payload.get("tool_trace") or []),
                        )
                        extracted = payload.get("extracted_constraints")
                        if isinstance(extracted, dict) and extracted:
                            update_chat_session_constraints(
                                persist_db,
                                session_id=sid,
                                session_constraints=extracted,
                            )
                        persist_db.commit()
                yield f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/confirm", response_model=ChatResponse)
async def chat_confirm_endpoint(
    body: ConfirmOrderRequest,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> ChatResponse:
    token = _extract_mcp_token(request, credentials)
    ensure_chat_session(db, user, session_id=body.session_id)
    resp = await confirm_chat_order(
        user=user,
        bearer_token=token,
        session_id=body.session_id,
        confirmed=body.confirmed,
        confirm_high_value=body.confirm_high_value,
        checkpointer=_get_checkpointer(),
    )
    append_chat_message(
        db,
        session_id=body.session_id,
        role="assistant",
        content=resp.reply,
        tool_trace=[t.model_dump() for t in resp.tool_trace],
    )
    return resp


@router.get("/chat/sessions")
def list_sessions_endpoint(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict[str, Any]]:
    return list_user_chat_sessions(db, user)


@router.get("/chat/sessions/{session_id}")
def get_session_endpoint(
    session_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, Any]:
    return get_user_chat_session_detail(db, user, session_id)
