"""FastAPI application entrypoint for Twiggy Genie."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.auth import router as auth_router
from backend.app.api.cart import router as cart_router
from backend.app.api.menu import router as menu_router
from backend.app.api.orders import router as orders_router
from backend.app.api.restaurants import router as restaurants_router
from backend.app.config import get_settings
from backend.app.core.errors import AppError


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Commerce API and food delivery search for Twiggy Genie.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    app.include_router(restaurants_router)
    app.include_router(menu_router)
    app.include_router(cart_router)
    app.include_router(orders_router)
    return app


app = create_app()
