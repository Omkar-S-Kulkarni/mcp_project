"""FastAPI application entrypoint for Twiggy Genie (REST API + FastMCP at /mcp)."""

from __future__ import annotations

import time
from collections.abc import MutableMapping
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.auth import router as auth_router
from backend.app.api.cart import router as cart_router
from backend.app.api.chat import router as chat_router
from backend.app.api.group_orders import router as group_orders_router
from backend.app.api.menu import router as menu_router
from backend.app.api.orders import router as orders_router
from backend.app.api.profile import router as profile_router
from backend.app.api.restaurants import router as restaurants_router
from backend.app.config import get_settings
from backend.app.core.errors import AppError, build_error_payload
from backend.app.core.logging_utils import (
    get_request_id,
    get_user_id,
    normalize_request_id,
    reset_request_id,
    reset_user_id,
    set_request_id,
    set_user_id,
)
from backend.app.db.session import get_db
from backend.app.mcp.server import create_mcp_app
from backend.app.observability import configure_logging, get_app_logger

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
)

_HTTP_STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}


class RequestContextMiddleware:
    """ASGI middleware binding X-Request-Id and emitting structured JSON access logs."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.logger = get_app_logger("twiggy.http")

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_dict = {k.lower(): v for k, v in scope.get("headers", [])}
        raw_req_id = headers_dict.get(b"x-request-id")
        incoming_rid = raw_req_id.decode("latin-1", errors="ignore") if raw_req_id else None
        request_id = normalize_request_id(incoming_rid)
        scope_state = scope.setdefault("state", {})
        if isinstance(scope_state, dict):
            scope_state["request_id"] = request_id

        rid_token = set_request_id(request_id)
        uid_token = set_user_id(None)
        started = time.perf_counter()
        status_code = 500

        async def _send_with_request_id(message: MutableMapping[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                hdrs = list(message.get("headers", []))
                if not any(k.lower() == b"x-request-id" for k, _ in hdrs):
                    hdrs.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": hdrs}
            await send(message)

        try:
            await self.app(scope, receive, _send_with_request_id)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self.logger.info(
                "http_request",
                extra={
                    "event": "http_request",
                    "method": scope.get("method", ""),
                    "path": scope.get("path", ""),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "request_id": request_id,
                    "user_id": get_user_id(),
                },
            )
            reset_user_id(uid_token)
            reset_request_id(rid_token)


class SecurityMiddleware:
    """Pure ASGI middleware enforcing max request body size and defense-in-depth headers."""

    def __init__(self, app: Any, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_dict = {k.lower(): v for k, v in scope.get("headers", [])}
        content_len_raw = headers_dict.get(b"content-length")
        if content_len_raw is not None:
            try:
                if int(content_len_raw.decode("ascii")) > self.max_body_bytes:
                    resp = JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content=build_error_payload(
                            code="PAYLOAD_TOO_LARGE",
                            message=f"Request body exceeds limit of {self.max_body_bytes} bytes.",
                            request_id=get_request_id(),
                        ),
                    )
                    await resp(scope, receive, send)
                    return
            except ValueError:
                pass

        received_bytes = 0

        async def _bounded_receive() -> dict[str, Any]:
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body", b"")
                received_bytes += len(body)
                if received_bytes > self.max_body_bytes:
                    raise AppError(
                        code="PAYLOAD_TOO_LARGE",
                        message=f"Request body exceeds limit of {self.max_body_bytes} bytes.",
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    )
            return message

        async def _send_with_headers(message: MutableMapping[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                hdrs = list(message.get("headers", []))
                existing = {k.lower() for k, _ in hdrs}
                for key, val in _SECURITY_HEADERS:
                    if key not in existing:
                        hdrs.append((key, val))
                message = {**message, "headers": hdrs}
            await send(message)

        try:
            await self.app(scope, _bounded_receive, _send_with_headers)
        except AppError as exc:
            resp = JSONResponse(
                status_code=exc.status_code,
                content=exc.to_payload(request_id=get_request_id()),
                headers=exc.headers or None,
            )
            await resp(scope, receive, _send_with_headers)


def _normalize_http_exception_payload(exc: StarletteHTTPException) -> dict[str, Any]:
    request_id = get_request_id()
    default_code = _HTTP_STATUS_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
    detail = exc.detail
    if isinstance(detail, dict):
        code = str(detail.get("code") or default_code)
        message = str(detail.get("message") or "HTTP error.")
        fix_hint = detail.get("fix_hint")
        extra_details = detail.get("details")
        return build_error_payload(
            code=code,
            message=message,
            fix_hint=str(fix_hint) if fix_hint else None,
            details=extra_details if isinstance(extra_details, dict) else None,
            request_id=request_id,
        )
    return build_error_payload(
        code=default_code,
        message=str(detail) if detail else "HTTP error.",
        request_id=request_id,
    )


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app_logger = get_app_logger("twiggy.api")
    mcp_app = create_mcp_app()

    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Commerce API, MCP server (/mcp), and Genie agent for Twiggy Genie.",
        lifespan=mcp_app.lifespan,
    )
    app.add_middleware(
        SecurityMiddleware,
        max_body_bytes=settings.max_request_body_bytes,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-CSRF-Token",
            "X-Request-Id",
            "Accept",
            "Mcp-Session-Id",
            "Idempotency-Key",
        ],
        expose_headers=["X-Request-Id", "X-Idempotent-Replay"],
    )
    app.add_middleware(RequestContextMiddleware)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        app_logger.warning(
            "app_error",
            extra={
                "event": "app_error",
                "code": exc.code,
                "status_code": exc.status_code,
                "message_detail": exc.message,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_payload(request_id=get_request_id()),
            headers=exc.headers or None,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        payload = _normalize_http_exception_payload(exc)
        app_logger.warning(
            "http_exception",
            extra={
                "event": "http_error",
                "code": payload["code"],
                "status_code": exc.status_code,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=payload,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid input")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        app_logger.warning(
            "validation_error",
            extra={
                "event": "validation_error",
                "code": "VALIDATION_ERROR",
                "error_count": len(errors),
            },
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=build_error_payload(
                code="VALIDATION_ERROR",
                message="Request validation failed.",
                fix_hint="Check the invalid fields in details.errors and retry.",
                details={"errors": errors},
                request_id=get_request_id(),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        req_id = get_request_id()
        if not req_id:
            state_rid = getattr(request.state, "request_id", None)
            req_id = (
                state_rid
                if isinstance(state_rid, str) and state_rid
                else normalize_request_id(request.headers.get("x-request-id"))
            )
        app_logger.exception(
            "unhandled_exception",
            exc_info=exc,
            extra={
                "event": "unhandled_exception",
                "method": request.method,
                "path": request.url.path,
                "request_id": req_id,
            },
        )
        headers = {"X-Request-Id": req_id} if req_id else None
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="INTERNAL_ERROR",
                message="An unexpected error occurred.",
                fix_hint="Retry shortly or share request_id if the issue persists.",
                request_id=req_id,
            ),
            headers=headers,
        )

    @app.get("/health", tags=["system"])
    def health(db: Annotated[Session, Depends(get_db)]) -> JSONResponse:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "error", "database": "unavailable"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "database": "ok"},
        )

    app.include_router(auth_router)
    app.include_router(profile_router)
    app.include_router(restaurants_router)
    app.include_router(menu_router)
    app.include_router(cart_router)
    app.include_router(orders_router)
    app.include_router(chat_router)
    app.include_router(group_orders_router)

    async def _mcp_or_json_404(scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = str(scope.get("path", ""))
            if path != "/mcp" and not path.startswith("/mcp/"):
                resp = JSONResponse(
                    status_code=status.HTTP_404_NOT_FOUND,
                    content=build_error_payload(
                        code="NOT_FOUND",
                        message=f"Route '{path}' was not found.",
                        request_id=get_request_id(),
                    ),
                )
                await resp(scope, receive, send)
                return
        await mcp_app(scope, receive, send)

    # Mount at root so FastMCP handles /mcp directly without a 307 redirect to /mcp/.
    app.mount("/", _mcp_or_json_404)
    return app


app = create_app()
