"""Discover free tool-calling OpenRouter models and benchmark 3-4 candidates on 10 intents."""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field, SecretStr

from backend.app.agent.graph import SYSTEM_PROMPT
from backend.app.agent.router import _compute_cost_usd, _extract_token_usage
from backend.app.config import get_settings

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_INTENTS_PATH = Path("data/twiggy_genie_v1/intents.json")


class _SearchArgs(BaseModel):
    query: str | None = Field(default=None, description="Optional restaurant/cuisine keyword")
    city: str | None = Field(default=None, description="City name")
    cuisine: str | None = Field(default=None, description="Exact cuisine")
    dish_query: str | None = Field(default=None, description="Dish keyword")
    max_price_rupees: int | None = Field(default=None, gt=0, description="Max dish price in rupees")
    max_eta_minutes: int | None = Field(default=None, gt=0, description="Max ETA in minutes")
    max_spice: int | None = Field(default=None, ge=0, le=5, description="Max spice 0-5")
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0, description="Min rating")


class _MenuArgs(BaseModel):
    restaurant_id: str = Field(min_length=1, max_length=16, description="Restaurant id")
    query: str | None = Field(default=None, description="Dish keyword")
    max_price_rupees: int | None = Field(default=None, gt=0, description="Max price in rupees")


class _AddCartArgs(BaseModel):
    dish_id: str = Field(min_length=1, max_length=16, description="Dish id")
    quantity: int = Field(default=1, ge=1, le=50, description="Quantity")


class _EmptyArgs(BaseModel):
    pass


def _benchmark_tools() -> list[StructuredTool]:
    def _noop(**_kwargs: Any) -> str:
        return "{}"

    return [
        StructuredTool.from_function(
            func=_noop,
            name="search_restaurants",
            description="Search open restaurants and safe matching dishes by city, cuisine, dish_query, max_price_rupees, max_eta_minutes, max_spice, min_rating.",
            args_schema=_SearchArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="get_menu",
            description="Fetch menu for a known restaurant_id.",
            args_schema=_MenuArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="add_to_cart",
            description="Add a safe dish_id to the cart.",
            args_schema=_AddCartArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="view_cart",
            description="View current cart.",
            args_schema=_EmptyArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="preview_order",
            description="Preview cart totals, ETA, and safety receipt.",
            args_schema=_EmptyArgs,
        ),
    ]


def discover_free_tool_calling_models(
    *,
    models_url: str = OPENROUTER_MODELS_URL,
    limit: int = 15,
    timeout_seconds: float = 20.0,
) -> list[str]:
    """Query OpenRouter /models and return free models advertising tool-calling support."""
    resp = httpx.get(models_url, timeout=timeout_seconds)
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data") or []
    discovered: list[str] = []
    for entry in data:
        model_id = str(entry.get("id") or "")
        if not model_id or model_id == "openrouter/free":
            continue
        pricing = entry.get("pricing") or {}
        is_free = ":free" in model_id or (
            str(pricing.get("prompt")) == "0" and str(pricing.get("completion")) == "0"
        )
        params = entry.get("supported_parameters") or []
        if is_free and "tools" in params:
            discovered.append(model_id)
    return discovered[:limit]


def load_sample_intents(
    path: Path = DEFAULT_INTENTS_PATH, *, count: int = 10
) -> list[dict[str, Any]]:
    """Load `count` distinct user intents from the dataset intents file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    seen_texts: set[str] = set()
    selected: list[dict[str, Any]] = []
    for item in raw:
        text = str(item.get("text") or "").strip()
        if not text or text in seen_texts:
            continue
        seen_texts.add(text)
        selected.append(item)
        if len(selected) >= count:
            break
    return selected


@dataclass
class ModelBenchmarkResult:
    model: str
    intents_run: int
    successes: int
    failures: int
    success_rate: float
    p50_latency_ms: float
    avg_latency_ms: float
    total_tokens: int
    actual_cost_usd: float
    list_price_equivalent_usd: float
    error_samples: list[str] = field(default_factory=list)


def select_best_model(results: list[ModelBenchmarkResult]) -> ModelBenchmarkResult | None:
    """Choose the highest-success-rate model (tie-break: lowest p50 latency)."""
    if not results:
        return None
    return sorted(
        results,
        key=lambda r: (-r.success_rate, r.p50_latency_ms, r.avg_latency_ms),
    )[0]


async def benchmark_models_on_intents(
    *,
    models: list[str],
    intents: list[dict[str, Any]],
    api_key: str,
    base_url: str,
    timeout_seconds: float = 20.0,
) -> list[ModelBenchmarkResult]:
    """Run each candidate model across the given intents and collect success/latency/token metrics."""
    tools = _benchmark_tools()
    results: list[ModelBenchmarkResult] = []

    for model_id in models:
        chat = ChatOpenAI(
            base_url=base_url,
            api_key=SecretStr(api_key),
            model=model_id,
            temperature=0,
            timeout=timeout_seconds,
            max_retries=0,
        ).bind_tools(tools)

        latencies: list[float] = []
        successes = 0
        total_prompt = 0
        total_comp = 0
        errors: list[str] = []

        for intent in intents:
            city = str(intent.get("city") or "Mumbai")
            diet = str(intent.get("diet") or "veg")
            allergens = ", ".join(intent.get("allergens") or []) or "none"
            sys_msg = SystemMessage(
                content=f"{SYSTEM_PROMPT}\nUser profile: city={city}; diet={diet}; allergens={allergens}"
            )
            human_msg = HumanMessage(content=str(intent["text"]))
            t0 = time.perf_counter()
            try:
                ai_msg = await chat.ainvoke([sys_msg, human_msg])
                lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                latencies.append(lat_ms)
                pt, ct, _ = _extract_token_usage(ai_msg)  # type: ignore[arg-type]
                total_prompt += pt
                total_comp += ct
                tool_calls = getattr(ai_msg, "tool_calls", None) or []
                invalid_calls = getattr(ai_msg, "invalid_tool_calls", None) or []
                if tool_calls and not invalid_calls:
                    successes += 1
                elif (
                    isinstance(ai_msg.content, str) and ai_msg.content.strip() and not invalid_calls
                ):
                    # Clarifying question without invalid tool call also counts as valid turn.
                    successes += 1
                else:
                    errors.append(f"invalid/empty response: {invalid_calls or 'empty'}")
            except Exception as exc:
                lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                latencies.append(lat_ms)
                errors.append(f"{type(exc).__name__}: {str(exc)[:100]}")

        total = len(intents)
        actual_usd, list_usd = _compute_cost_usd(total_prompt, total_comp, is_free=True)
        results.append(
            ModelBenchmarkResult(
                model=model_id,
                intents_run=total,
                successes=successes,
                failures=total - successes,
                success_rate=round(successes / total, 3) if total else 0.0,
                p50_latency_ms=round(statistics.median(latencies), 2) if latencies else 0.0,
                avg_latency_ms=round(statistics.mean(latencies), 2) if latencies else 0.0,
                total_tokens=total_prompt + total_comp,
                actual_cost_usd=actual_usd,
                list_price_equivalent_usd=list_usd,
                error_samples=errors[:3],
            )
        )
    return results


def render_benchmark_markdown(
    *,
    discovered_models: list[str],
    results: list[ModelBenchmarkResult],
    winner: ModelBenchmarkResult | None,
) -> str:
    lines = [
        "# Free Tool-Calling Model Benchmark (GUIDE §12)",
        "",
        f"Discovered free tool-calling models from OpenRouter (`{len(discovered_models)}` shown): "
        + ", ".join(f"`{m}`" for m in discovered_models),
        "",
        "| Model | Intents | Success | Rate | p50 Latency (ms) | Total Tokens | Actual Cost | List-Price Equiv | Notes |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in results:
        note = "; ".join(r.error_samples) if r.error_samples else "clean"
        lines.append(
            f"| `{r.model}` | {r.intents_run} | {r.successes} | {r.success_rate:.0%} | "
            f"{r.p50_latency_ms:.1f} | {r.total_tokens} | ${r.actual_cost_usd:.4f} | "
            f"${r.list_price_equivalent_usd:.6f} | {note} |"
        )
    lines.append("")
    if winner is not None:
        lines.append(
            f"**Selected primary model:** `{winner.model}` "
            f"(success rate {winner.success_rate:.0%}, p50 {winner.p50_latency_ms:.1f} ms)."
        )
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Discover and benchmark free OpenRouter models on 10 intents."
    )
    parser.add_argument(
        "--models", type=str, default="", help="Comma-separated model ids (optional)."
    )
    parser.add_argument(
        "--intents-count", type=int, default=10, help="Number of intents (default 10)."
    )
    parser.add_argument(
        "--output", type=Path, default=Path("docs/model_benchmark.md"), help="Markdown report path."
    )
    args = parser.parse_args()

    settings = get_settings()
    if not settings.openrouter_api_key.strip():
        print("OPENROUTER_API_KEY is not configured in .env")
        return 1

    discovered = discover_free_tool_calling_models(limit=15)
    candidates: list[str]
    if args.models.strip():
        candidates = [m.strip() for m in args.models.split(",") if m.strip()]
    else:
        preferred = [
            "nvidia/nemotron-3.5-lightning:free",
            "scaledown/toolcall-fast:free",
            "google/gemma-4-31b-it:free",
            "z-ai/glm-5.3:free",
        ]
        candidates = [m for m in preferred if m in discovered]
        for m in discovered:
            if m not in candidates and len(candidates) < 4:
                candidates.append(m)

    intents = load_sample_intents(count=args.intents_count)
    results = asyncio.run(
        benchmark_models_on_intents(
            models=candidates,
            intents=intents,
            api_key=settings.openrouter_api_key.strip(),
            base_url=settings.openrouter_base_url.strip(),
        )
    )
    winner = select_best_model(results)
    md = render_benchmark_markdown(discovered_models=discovered, results=results, winner=winner)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
