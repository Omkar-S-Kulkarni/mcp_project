"""Tests for P35: catalog/MCP caching, quota-exhausted message, and MCP search load test."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.outputs import ChatResult
from sqlalchemy.orm import sessionmaker

from backend.app.agent.router import ProviderSpec, ResilientModelRouter, TurnTelemetryAccumulator
from backend.app.core.errors import AppError
from backend.app.db.seed import DEFAULT_DATA_DIR, seed_from_dir
from backend.app.db.session import make_engine
from backend.app.services.restaurants import SearchParams, clear_catalog_cache, search_restaurants
from backend.evals.load_mcp_search import run_mcp_search_load


class _Quota429Model(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-429"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
        resp = httpx.Response(429, request=req)
        raise httpx.HTTPStatusError(
            "429 Too Many Requests: free-models-per-day", request=req, response=resp
        )


def test_catalog_cache_speedup_and_parity(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'cache_test.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    eng = make_engine(db_url)
    fac = sessionmaker(bind=eng, expire_on_commit=False)

    try:
        clear_catalog_cache()
        with fac() as session:
            seed_from_dir(session, DEFAULT_DATA_DIR, strict=True)
            clear_catalog_cache()
            params = SearchParams(city="Hyderabad", dish_query="biryani", max_price_rupees=300)

            t0 = time.perf_counter()
            cold = search_restaurants(session, params)
            cold_ms = (time.perf_counter() - t0) * 1000.0

            t1 = time.perf_counter()
            warm = search_restaurants(session, params)
            warm_ms = (time.perf_counter() - t1) * 1000.0

            assert cold.total == warm.total
            assert [r.id for r in cold.items] == [r.id for r in warm.items]
            assert warm_ms < cold_ms
            assert warm_ms < 25.0
    finally:
        clear_catalog_cache()
        eng.dispose()


def test_router_quota_exhausted_message() -> None:
    router = ResilientModelRouter(
        providers=[
            ProviderSpec(
                name="openrouter", model="free-model", api_key="sk-test", base_url="https://x"
            ),
            ProviderSpec(name="groq", model="llama-3.3", api_key="gsk-test", base_url="https://y"),
        ],
        mode="live",
        telemetry=TurnTelemetryAccumulator(),
        model_factory=lambda _spec: _Quota429Model(),
        max_retry_after_seconds=0.0,
    )
    with pytest.raises(AppError) as exc_info:
        asyncio.run(router.ainvoke([HumanMessage(content="veg biryani")]))

    err = exc_info.value
    assert err.code == "LLM_UNAVAILABLE"
    assert err.status_code == 503
    assert "quota is exhausted" in err.message.lower()
    assert err.details and err.details.get("quota_exhausted") is True


def test_mcp_search_load_under_concurrency() -> None:
    stats = run_mcp_search_load(concurrency=5, rounds=4)
    assert stats["requests"] == 20
    assert float(stats["p95_ms"]) < 2000.0
    assert float(stats["rps"]) > 0.0
