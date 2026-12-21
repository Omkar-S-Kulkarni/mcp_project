"""Auth dependencies (Bearer + HttpOnly session + CSRF), rate limiters, and auth routes."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.clock import get_clock
from backend.app.config import get_settings
from backend.app.core.errors import AppError
from backend.app.core.logging_utils import set_user_id
from backend.app.core.security import generate_csrf_token, verify_csrf_token
from backend.app.db.session import get_db
from backend.app.schemas.auth import (
    AuthSessionResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    LogoutResponse,
    SignupRequest,
)
from backend.app.services.auth import (
    AuthenticatedUser,
    create_eval_user_and_token,
    login_user,
    register_user,
    resolve_user_from_token,
    revoke_session_token,
    to_user_profile_out,
)

SESSION_COOKIE_NAME = "twiggy_session"
CSRF_COOKIE_NAME = "twiggy_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"
_UNSAFE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

router = APIRouter(tags=["auth"])
_bearer_scheme = HTTPBearer(auto_error=False)


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by client/action."""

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


def _unauthorized(detail: str = "Invalid, expired, or missing credentials.") -> AppError:
    return AppError(
        code="UNAUTHORIZED",
        message=detail,
        status_code=status.HTTP_401_UNAUTHORIZED,
        fix_hint="Sign in or supply a valid Authorization: Bearer <token> header.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _csrf_forbidden() -> AppError:
    return AppError(
        code="CSRF_INVALID",
        message="Missing or invalid CSRF token.",
        status_code=status.HTTP_403_FORBIDDEN,
        fix_hint="Send a matching X-CSRF-Token header for cookie-authenticated mutations.",
    )


def _cookie_policy() -> tuple[bool, Literal["lax", "none"]]:
    settings = get_settings()
    secure = settings.effective_cookie_secure
    samesite: Literal["lax", "none"] = "none" if secure else "lax"
    return secure, samesite


def _set_auth_cookies(response: Response, *, session_token: str, csrf_token: str) -> None:
    settings = get_settings()
    secure, samesite = _cookie_policy()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        max_age=settings.session_ttl_seconds,
        path="/",
        httponly=True,
        secure=secure,
        samesite=samesite,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=settings.session_ttl_seconds,
        path="/",
        httponly=False,
        secure=secure,
        samesite=samesite,
    )


def _clear_auth_cookies(response: Response) -> None:
    secure, samesite = _cookie_policy()
    for name in (SESSION_COOKIE_NAME, CSRF_COOKIE_NAME):
        response.delete_cookie(key=name, path="/", secure=secure, samesite=samesite)


def _enforce_cookie_csrf_if_needed(request: Request) -> None:
    if request.method.upper() not in _UNSAFE_METHODS:
        return
    cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME)
    header_csrf = request.headers.get(CSRF_HEADER_NAME)
    if not verify_csrf_token(header_csrf, cookie_csrf):
        raise _csrf_forbidden()


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> AuthenticatedUser:
    current_time = clock()
    if request.headers.get("authorization"):
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not credentials.credentials
        ):
            raise _unauthorized()
        user = resolve_user_from_token(db, credentials.credentials, now=current_time)
        if user is None:
            raise _unauthorized()
        set_user_id(user.user_id)
        return user

    session_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if not session_cookie:
        raise _unauthorized()
    user = resolve_user_from_token(db, session_cookie, now=current_time)
    if user is None:
        raise _unauthorized()
    _enforce_cookie_csrf_if_needed(request)
    set_user_id(user.user_id)
    return user


def get_optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> AuthenticatedUser | None:
    current_time = clock()
    if request.headers.get("authorization"):
        if (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not credentials.credentials
        ):
            raise _unauthorized()
        user = resolve_user_from_token(db, credentials.credentials, now=current_time)
        if user is None:
            raise _unauthorized()
        set_user_id(user.user_id)
        return user

    session_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if session_cookie:
        user = resolve_user_from_token(db, session_cookie, now=current_time)
        if user is None:
            raise _unauthorized()
        _enforce_cookie_csrf_if_needed(request)
        set_user_id(user.user_id)
        return user

    return None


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


def _get_auth_limiter(request: Request) -> SlidingWindowLimiter:
    limiter = getattr(request.app.state, "auth_limiter", None)
    if isinstance(limiter, SlidingWindowLimiter):
        return limiter
    settings = get_settings()
    limiter = SlidingWindowLimiter(
        max_requests=settings.auth_rate_limit,
        window_seconds=settings.auth_rate_window_seconds,
    )
    request.app.state.auth_limiter = limiter
    return limiter


def _enforce_rate_limit(limiter: SlidingWindowLimiter, key: str, message: str) -> None:
    allowed, retry_after = limiter.allow(key)
    if not allowed:
        raise AppError(
            code="RATE_LIMITED",
            message=message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            fix_hint=f"Retry after {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )


@router.post("/api/eval/token", response_model=EvalTokenResponse)
def issue_eval_token(
    body: EvalTokenRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> EvalTokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    _enforce_rate_limit(
        _get_eval_limiter(request),
        client_ip,
        "Too many eval token requests. Try again shortly.",
    )
    token = create_eval_user_and_token(db, body)
    return EvalTokenResponse(token=token)


@router.post(
    "/api/auth/signup",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(
    body: SignupRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> AuthSessionResponse:
    client_ip = request.client.host if request.client else "unknown"
    _enforce_rate_limit(
        _get_auth_limiter(request),
        f"signup:{client_ip}",
        "Too many authentication attempts. Try again shortly.",
    )
    user, raw_session = register_user(db, body, now=clock())
    csrf_token = generate_csrf_token()
    _set_auth_cookies(response, session_token=raw_session, csrf_token=csrf_token)
    return AuthSessionResponse(user=to_user_profile_out(user), csrf_token=csrf_token)


@router.post("/api/auth/login", response_model=AuthSessionResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> AuthSessionResponse:
    client_ip = request.client.host if request.client else "unknown"
    limiter = _get_auth_limiter(request)
    _enforce_rate_limit(
        limiter,
        f"login-ip:{client_ip}",
        "Too many authentication attempts. Try again shortly.",
    )
    _enforce_rate_limit(
        limiter,
        f"login-acct:{client_ip}:{body.email}",
        "Too many authentication attempts. Try again shortly.",
    )
    user, raw_session = login_user(db, body, now=clock())
    csrf_token = generate_csrf_token()
    _set_auth_cookies(response, session_token=raw_session, csrf_token=csrf_token)
    return AuthSessionResponse(user=to_user_profile_out(user), csrf_token=csrf_token)


@router.post("/api/auth/logout", response_model=LogoutResponse)
def logout(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> LogoutResponse:
    has_bearer = bool(
        credentials and credentials.scheme.lower() == "bearer" and credentials.credentials
    )
    session_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if session_cookie and not has_bearer:
        _enforce_cookie_csrf_if_needed(request)
    raw_token = (
        credentials.credentials if has_bearer and credentials is not None else session_cookie
    )
    revoke_session_token(db, raw_token, now=clock())
    _clear_auth_cookies(response)
    return LogoutResponse()


@router.get("/api/auth/me", response_model=AuthSessionResponse)
def read_me(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthSessionResponse:
    csrf_token = request.cookies.get(CSRF_COOKIE_NAME) or generate_csrf_token()
    if request.cookies.get(SESSION_COOKIE_NAME) and not request.cookies.get(CSRF_COOKIE_NAME):
        secure, samesite = _cookie_policy()
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_token,
            max_age=get_settings().session_ttl_seconds,
            path="/",
            httponly=False,
            secure=secure,
            samesite=samesite,
        )
    return AuthSessionResponse(user=to_user_profile_out(user), csrf_token=csrf_token)
