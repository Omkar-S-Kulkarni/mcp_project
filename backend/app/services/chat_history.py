"""Database persistence for ChatSession and Message rows (GUIDE §5)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.errors import AppError
from backend.app.db.models import ChatSession, Message
from backend.app.services.auth import AuthenticatedUser


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def ensure_chat_session(
    session: Session,
    user: AuthenticatedUser,
    *,
    session_id: str,
    title_hint: str | None = None,
) -> ChatSession:
    """Load an existing user-owned ChatSession or create one; block cross-user session access."""
    existing = session.get(ChatSession, session_id)
    if existing is not None:
        if existing.user_id != user.user_id:
            raise AppError(
                code="NOT_FOUND",
                message=f"Chat session '{session_id}' not found.",
                status_code=404,
                fix_hint="Omit session_id to start a new chat session.",
            )
        return existing

    cleaned_title = (title_hint or "New order chat").strip()[:200] or "New order chat"
    row = ChatSession(
        id=session_id,
        user_id=user.user_id,
        title=cleaned_title,
        session_constraints={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def append_chat_message(
    session: Session,
    *,
    session_id: str,
    role: str,
    content: str,
    tool_trace: list[dict[str, Any]] | None = None,
) -> Message:
    """Persist a user or assistant message and bump ChatSession.updated_at."""
    msg = Message(
        id=str(uuid4()),
        session_id=session_id,
        role=role,
        content=content,
        tool_trace=tool_trace,
    )
    session.add(msg)
    chat_row = session.get(ChatSession, session_id)
    if chat_row is not None:
        chat_row.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(msg)
    return msg


def update_chat_session_constraints(
    session: Session,
    *,
    session_id: str,
    session_constraints: dict[str, Any],
) -> None:
    """Persist extracted/tightened session constraints on ChatSession."""
    chat_row = session.get(ChatSession, session_id)
    if chat_row is None:
        return
    chat_row.session_constraints = dict(session_constraints)
    chat_row.updated_at = datetime.now(UTC)
    session.commit()


def list_user_chat_sessions(session: Session, user: AuthenticatedUser) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ChatSession)
        .where(ChatSession.user_id == user.user_id)
        .order_by(ChatSession.updated_at.desc())
        .limit(50)
    ).all()
    return [
        {
            "session_id": r.id,
            "title": r.title,
            "session_constraints": r.session_constraints,
            "created_at": _ensure_utc(r.created_at).isoformat(),
            "updated_at": _ensure_utc(r.updated_at).isoformat(),
        }
        for r in rows
    ]


def get_user_chat_session_detail(
    session: Session, user: AuthenticatedUser, session_id: str
) -> dict[str, Any]:
    chat_row = session.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.user_id)
    )
    if chat_row is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Chat session '{session_id}' not found.",
            status_code=404,
        )
    msgs = session.scalars(
        select(Message).where(Message.session_id == session_id).order_by(Message.created_at.asc())
    ).all()
    return {
        "session_id": chat_row.id,
        "title": chat_row.title,
        "session_constraints": chat_row.session_constraints,
        "created_at": _ensure_utc(chat_row.created_at).isoformat(),
        "updated_at": _ensure_utc(chat_row.updated_at).isoformat(),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "tool_trace": m.tool_trace or [],
                "created_at": _ensure_utc(m.created_at).isoformat(),
            }
            for m in msgs
        ],
    }
