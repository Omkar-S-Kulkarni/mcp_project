"""Auth dependency, rate limiter, and POST /api/eval/token endpoint (GUIDE §3)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db.session import get_db
from backend.app.schemas.auth import EvalTokenRequest, EvalTokenResponse
from backend.app.services.auth import (
    AuthenticatedUser,
    create_eval_user_and_token,
    resolve_user_from_token,
)

router = APIRouter(tags=["auth"])
_bearer_scheme = HTTPBearer(auto_error=False)


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by client IP."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> tuple[bool, int]:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (ts - bucket[0])) + 1)
                return False, retry_after
            bucket.append(ts)
            return True, 0


def _unauthorized(detail: str = "Invalid or missing bearer token.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "UNAUTHORIZED", "message": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized()
    user = resolve_user_from_token(db, credentials.credentials)
    if user is None:
        raise _unauthorized()
    return user


def get_optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedUser | None:
    auth_header = request.headers.get("authorization")
    if not auth_header:
        return None
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized()
    user = resolve_user_from_token(db, credentials.credentials)
    if user is None:
        raise _unauthorized()
    return user


def _get_eval_limiter(request: Request) -> SlidingWindowLimiter:
    limiter = getattr(request.app.state, "eval_token_limiter", None)
    if isinstance(limiter, SlidingWindowLimiter):
        return limiter
    settings = get_settings()
    limiter = SlidingWindowLimiter(
        max_requests=settings.eval_token_rate_limit,
        window_seconds=settings.eval_token_rate_window_seconds,
    )
    request.app.state.eval_token_limiter = limiter
    return limiter


@router.post("/api/eval/token", response_model=EvalTokenResponse)
def issue_eval_token(
    body: EvalTokenRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> EvalTokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = _get_eval_limiter(request).allow(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "RATE_LIMITED",
                "message": "Too many eval token requests. Try again shortly.",
            },
            headers={"Retry-After": str(retry_after)},
        )
    token = create_eval_user_and_token(db, body)
    return EvalTokenResponse(token=token)
