"""FastAPI application entrypoint for Twiggy Genie (REST API + FastMCP at /mcp)."""

from __future__ import annotations

from typing import Annotated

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
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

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
