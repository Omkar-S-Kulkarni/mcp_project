"""FastAPI application entrypoint for Twiggy Genie (REST API + FastMCP at /mcp)."""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.api.auth import router as auth_router
from backend.app.api.cart import router as cart_router
from backend.app.api.chat import router as chat_router
from backend.app.api.menu import router as menu_router
from backend.app.api.orders import router as orders_router
from backend.app.api.profile import router as profile_router
from backend.app.api.restaurants import router as restaurants_router
from backend.app.config import get_settings
from backend.app.core.errors import AppError
from backend.app.db.session import get_db
from backend.app.mcp.server import create_mcp_app

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
)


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
                        content={
                            "code": "PAYLOAD_TOO_LARGE",
                            "message": f"Request body exceeds limit of {self.max_body_bytes} bytes.",
                        },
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
            resp = JSONResponse(status_code=exc.status_code, content=exc.to_payload())
            await resp(scope, receive, _send_with_headers)


def create_app() -> FastAPI:
    settings = get_settings()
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
            "Accept",
            "Mcp-Session-Id",
            "Idempotency-Key",
        ],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."},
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
    # Mount at root so FastMCP handles /mcp directly without a 307 redirect to /mcp/.
    app.mount("/", mcp_app)
    return app


app = create_app()
