"""FastAPI routes for order preview, placement, and status."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.auth import get_current_user
from backend.app.api.clock import get_clock
from backend.app.core.commerce import TERMINAL_STATUSES
from backend.app.core.errors import AppError
from backend.app.db.session import get_db, get_session_factory
from backend.app.schemas.order import (
    AdvanceOrderRequest,
    OrderOut,
    OrderPreviewOut,
    OrderPreviewRequest,
    PlaceOrderRequest,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.orders import (
    advance_order,
    cancel_order,
    get_order_status,
    list_orders,
    place_order,
    preview_order,
)


class CancelOrderRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=250)


router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewOut)
def preview(
    body: OrderPreviewRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderPreviewOut:
    return preview_order(
        db,
        user,
        delivery_address=body.delivery_address,
        request_budget_paise=body.max_budget_rupees * 100 if body.max_budget_rupees else None,
        now=clock(),
    )


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def place(
    body: PlaceOrderRequest,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
) -> OrderOut:
    header_key = idempotency_key_header.strip() if idempotency_key_header else None
    body_key = body.idempotency_key.strip() if body.idempotency_key else None
    if header_key and body_key and header_key != body_key:
        raise AppError(
            code="IDEMPOTENCY_KEY_MISMATCH",
            message="Idempotency-Key header does not match body idempotency_key.",
            status_code=400,
        )
    effective_key = body_key or header_key
    order = place_order(
        db,
        user,
        confirmation_id=body.confirmation_id,
        confirm_high_value=body.confirm_high_value,
        delivery_address=body.delivery_address,
        idempotency_key=effective_key,
        now=clock(),
    )
    if order.idempotent_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return order


@router.get("", response_model=list[OrderOut])
def get_all_orders(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> list[OrderOut]:
    return list_orders(db, user, now=clock())


@router.get("/{order_id}", response_model=OrderOut)
def get_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> OrderOut:
    return get_order_status(db, user, order_id, now=clock())


@router.get("/{order_id}/events")
async def stream_order_events(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    last_event_id_header: Annotated[
        str | None, Header(alias="Last-Event-ID", max_length=64)
    ] = None,
    last_event_id: Annotated[str | None, Query(max_length=64)] = None,
    poll_ms: Annotated[int, Query(ge=50, le=5000)] = 500,
) -> StreamingResponse:
    """Authenticated SSE stream pushing order lifecycle transitions without duplicates."""
    initial = get_order_status(db, user, order_id, now=clock())
    cursor = (last_event_id_header or last_event_id or "").strip() or None
    emitted_statuses: set[str] = set()
    if cursor:
        initial_statuses = [ev.status for ev in initial.events]
        if cursor in initial_statuses:
            idx = initial_statuses.index(cursor)
            emitted_statuses.update(initial_statuses[: idx + 1])

    async def event_generator() -> AsyncIterator[str]:
        try:
            first_tick = True
            idle_seconds = 0.0
            sleep_sec = poll_ms / 1000.0
            while True:
                if await request.is_disconnected():
                    break
                if first_tick:
                    current_order = initial
                    first_tick = False
                else:
                    with get_session_factory()() as poll_db:
                        current_order = get_order_status(poll_db, user, order_id, now=clock())

                emitted_any = False
                for ev in current_order.events:
                    if ev.status not in emitted_statuses:
                        emitted_statuses.add(ev.status)
                        emitted_any = True
                        payload = {
                            "order_id": current_order.order_id,
                            "status": ev.status,
                            "note": ev.note,
                            "occurred_at": ev.occurred_at.isoformat(),
                            "remaining_eta_minutes": current_order.remaining_eta_minutes,
                            "eta_minutes": current_order.eta_minutes,
                        }
                        yield (
                            f"id: {ev.status}\n"
                            f"event: order_status\n"
                            f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        )

                if current_order.status in TERMINAL_STATUSES:
                    done_payload = {
                        "order_id": current_order.order_id,
                        "status": current_order.status,
                        "remaining_eta_minutes": current_order.remaining_eta_minutes,
                    }
                    yield f"event: done\ndata: {json.dumps(done_payload, ensure_ascii=False)}\n\n"
                    break

                if emitted_any:
                    idle_seconds = 0.0
                else:
                    idle_seconds += sleep_sec
                    if idle_seconds >= 15.0:
                        idle_seconds = 0.0
                        yield ": keepalive\n\n"

                await asyncio.sleep(sleep_sec)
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


@router.post("/{order_id}/advance", response_model=OrderOut)
def advance_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    body: AdvanceOrderRequest | None = None,
) -> OrderOut:
    """Dev-only endpoint to fast-forward an order along legal lifecycle transitions."""
    return advance_order(
        db,
        user,
        order_id,
        target_status=body.target_status if body else None,
        now=clock(),
    )


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_single_order(
    order_id: Annotated[str, Path(min_length=1, max_length=64)],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    body: CancelOrderRequest | None = None,
) -> OrderOut:
    return cancel_order(db, user, order_id, reason=body.reason if body else None, now=clock())
