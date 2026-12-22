"""Resilient LLM router (OpenRouter primary, Groq fallback, Retry-After, record/replay, telemetry)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from backend.app.config import Settings, get_settings
from backend.app.core.errors import AppError
from backend.app.core.security import redact_secrets
from backend.app.observability import get_app_logger
from backend.app.schemas.chat import LlmTelemetryOut

_LLM_LOGGER = get_app_logger("twiggy.llm")
_RETRY_AFTER_RE = re.compile(r"retry[-_\s]?after['\":=\s]+([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)

# Reference list-price equivalent ($ per 1M tokens) when running on $0 free tier.
_LIST_INPUT_USD_PER_M = 0.15
_LIST_OUTPUT_USD_PER_M = 0.60


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    api_key: str
    model: str
    is_free_tier: bool = True


@dataclass
class LlmCallTelemetry:
    provider: str
    model: str
    mode: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    actual_cost_usd: float
    list_price_equivalent_usd: float
    fallback_used: bool = False


@dataclass
class TurnTelemetryAccumulator:
    calls: list[LlmCallTelemetry] = field(default_factory=list)

    def add(self, entry: LlmCallTelemetry) -> None:
        self.calls.append(entry)

    def to_schema(self) -> LlmTelemetryOut | None:
        if not self.calls:
            return None
        last = self.calls[-1]
        return LlmTelemetryOut(
            provider=last.provider,
            model=last.model,
            mode=last.mode,
            calls=len(self.calls),
            fallback_used=any(c.fallback_used for c in self.calls),
            prompt_tokens=sum(c.prompt_tokens for c in self.calls),
            completion_tokens=sum(c.completion_tokens for c in self.calls),
            total_tokens=sum(c.total_tokens for c in self.calls),
            latency_ms=round(sum(c.latency_ms for c in self.calls), 2),
            actual_cost_usd=round(sum(c.actual_cost_usd for c in self.calls), 6),
            list_price_equivalent_usd=round(
                sum(c.list_price_equivalent_usd for c in self.calls), 6
            ),
        )


def _extract_status_code(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    resp = getattr(exc, "response", None)
    if resp is not None:
        code = getattr(resp, "status_code", None)
        if isinstance(code, int):
            return code
    text = str(exc)
    for candidate in (401, 403, 429, 500, 502, 503, 504):
        if (
            f" {candidate} " in text
            or f"Error code: {candidate}" in text
            or f"HTTP {candidate}" in text
        ):
            return candidate
    return None


def extract_retry_after_seconds(exc: Exception) -> float | None:
    """Extract Retry-After seconds from an exception's HTTP response headers or message."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                return max(0.0, float(str(raw).strip()))
            except ValueError:
                pass
    match = _RETRY_AFTER_RE.search(str(exc))
    if match:
        try:
            return max(0.0, float(match.group(1)))
        except ValueError:
            return None
    return None


def _is_retryable_or_fallback_error(exc: Exception) -> bool:
    code = _extract_status_code(exc)
    if code in (401, 403, 408, 429, 500, 502, 503, 504):
        return True
    name = type(exc).__name__.lower()
    if any(
        tok in name
        for tok in (
            "timeout",
            "connect",
            "ratelimit",
            "auth",
            "apiconnection",
            "apistatus",
            "internalserver",
            "outputparser",
            "malformed",
        )
    ):
        return True
    lowered = str(exc).lower()
    return any(
        tok in lowered
        for tok in (
            "rate limit",
            "retry-after",
            "timed out",
            "timeout",
            "connection",
            "invalid_api_key",
            "unauthorized",
            "malformed",
        )
    )


def _extract_token_usage(message: AIMessage) -> tuple[int, int, int]:
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict):
        prompt = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        comp = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        total = int(usage.get("total_tokens") or (prompt + comp))
        return prompt, comp, total
    meta = getattr(message, "response_metadata", None)
    if isinstance(meta, dict):
        tu = meta.get("token_usage") or meta.get("usage")
        if isinstance(tu, dict):
            prompt = int(tu.get("prompt_tokens") or tu.get("input_tokens") or 0)
            comp = int(tu.get("completion_tokens") or tu.get("output_tokens") or 0)
            total = int(tu.get("total_tokens") or (prompt + comp))
            return prompt, comp, total
    return 0, 0, 0


def _compute_cost_usd(
    prompt_tokens: int, completion_tokens: int, *, is_free: bool
) -> tuple[float, float]:
    list_equiv = (
        prompt_tokens * _LIST_INPUT_USD_PER_M + completion_tokens * _LIST_OUTPUT_USD_PER_M
    ) / 1_000_000.0
    actual = 0.0 if is_free else list_equiv
    return round(actual, 6), round(list_equiv, 6)


def _messages_fingerprint(messages: Sequence[BaseMessage], tool_names: Sequence[str]) -> str:
    serializable = [
        {
            "type": msg.type,
            "content": msg.content if isinstance(msg.content, str) else str(msg.content),
            "tool_calls": getattr(msg, "tool_calls", None),
            "name": getattr(msg, "name", None),
        }
        for msg in messages
    ]
    blob = json.dumps({"messages": serializable, "tools": list(tool_names)}, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def _serialize_ai_message(msg: AIMessage) -> dict[str, Any]:
    return {
        "content": msg.content if isinstance(msg.content, str) else str(msg.content),
        "tool_calls": list(msg.tool_calls or []),
        "usage_metadata": dict(msg.usage_metadata)
        if isinstance(msg.usage_metadata, dict)
        else None,
    }


def _deserialize_ai_message(data: dict[str, Any]) -> AIMessage:
    return AIMessage(
        content=str(data.get("content") or ""),
        tool_calls=list(data.get("tool_calls") or []),
        usage_metadata=data.get("usage_metadata"),
    )


def _load_recordings(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_recording(path: Path, key: str, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_recordings(path)
    existing[key] = payload
    path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")


def configured_providers(settings: Settings | None = None) -> list[ProviderSpec]:
    """Return ordered list of configured LLM providers (OpenRouter primary, Groq fallback)."""
    cfg = settings or get_settings()
    providers: list[ProviderSpec] = []
    if cfg.openrouter_api_key.strip() and cfg.openrouter_model.strip():
        providers.append(
            ProviderSpec(
                name="openrouter",
                base_url=cfg.openrouter_base_url.strip(),
                api_key=cfg.openrouter_api_key.strip(),
                model=cfg.openrouter_model.strip(),
                is_free_tier=":free" in cfg.openrouter_model.lower(),
            )
        )
    if cfg.groq_api_key.strip() and cfg.groq_model.strip():
        providers.append(
            ProviderSpec(
                name="groq",
                base_url=cfg.groq_base_url.strip(),
                api_key=cfg.groq_api_key.strip(),
                model=cfg.groq_model.strip(),
                is_free_tier=True,
            )
        )
    return providers


def _default_model_factory(spec: ProviderSpec, timeout_seconds: float) -> BaseChatModel:
    return ChatOpenAI(
        base_url=spec.base_url,
        api_key=SecretStr(spec.api_key),
        model=spec.model,
        temperature=0,
        timeout=timeout_seconds,
        max_retries=0,
    )


class ResilientModelRouter:
    """Async chat-model router implementing fallback, Retry-After, record/replay, and logging."""

    def __init__(
        self,
        *,
        providers: Sequence[ProviderSpec],
        mode: str = "live",
        record_path: Path = Path("data/llm_recordings.json"),
        max_retry_after_seconds: float = 2.0,
        timeout_seconds: float = 30.0,
        model_factory: Callable[[ProviderSpec], BaseChatModel] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        telemetry: TurnTelemetryAccumulator | None = None,
        secrets_to_mask: Sequence[str] = (),
        bound_tools: Sequence[BaseTool] = (),
    ) -> None:
        self.providers = list(providers)
        self.mode = mode.strip().lower() or "live"
        self.record_path = record_path
        self.max_retry_after_seconds = max_retry_after_seconds
        self.timeout_seconds = timeout_seconds
        self._model_factory = model_factory or (
            lambda spec: _default_model_factory(spec, timeout_seconds)
        )
        self._sleep = sleep_fn
        self.telemetry = telemetry if telemetry is not None else TurnTelemetryAccumulator()
        self._secrets = tuple(secrets_to_mask)
        self._bound_tools = list(bound_tools)

    def bind_tools(self, tools: Sequence[BaseTool], **_kwargs: Any) -> ResilientModelRouter:
        return ResilientModelRouter(
            providers=self.providers,
            mode=self.mode,
            record_path=self.record_path,
            max_retry_after_seconds=self.max_retry_after_seconds,
            timeout_seconds=self.timeout_seconds,
            model_factory=self._model_factory,
            sleep_fn=self._sleep,
            telemetry=self.telemetry,
            secrets_to_mask=self._secrets,
            bound_tools=tools,
        )

    def _log_call(self, entry: LlmCallTelemetry, *, status: str, error_detail: str = "") -> None:
        extra: dict[str, Any] = {
            "event": "llm_call",
            "provider": entry.provider,
            "model": entry.model,
            "mode": entry.mode,
            "status": status,
            "fallback_used": entry.fallback_used,
            "prompt_tokens": entry.prompt_tokens,
            "completion_tokens": entry.completion_tokens,
            "total_tokens": entry.total_tokens,
            "latency_ms": entry.latency_ms,
            "actual_cost_usd": entry.actual_cost_usd,
            "list_price_equivalent_usd": entry.list_price_equivalent_usd,
        }
        if error_detail:
            extra["error_detail"] = redact_secrets(error_detail, self._secrets)[:240]
        _LLM_LOGGER.info("llm_call", extra=extra)

    async def ainvoke(self, messages: Sequence[BaseMessage]) -> AIMessage:
        tool_names = [t.name for t in self._bound_tools]
        fp = _messages_fingerprint(messages, tool_names)

        if self.mode == "replay":
            t0 = time.perf_counter()
            recordings = _load_recordings(self.record_path)
            entry = recordings.get(fp)
            if entry is None:
                raise AppError(
                    code="LLM_REPLAY_MISS",
                    message="No recorded LLM response found for this prompt in replay mode.",
                    status_code=503,
                    fix_hint="Run once with LLM_MODE=record or switch LLM_MODE=live.",
                )
            msg = _deserialize_ai_message(entry["response"])
            prompt_tok, comp_tok, total_tok = _extract_token_usage(msg)
            _, list_usd = _compute_cost_usd(prompt_tok, comp_tok, is_free=True)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            tel = LlmCallTelemetry(
                provider=str(entry.get("provider") or "replay"),
                model=str(entry.get("model") or "replay"),
                mode="replay",
                prompt_tokens=prompt_tok,
                completion_tokens=comp_tok,
                total_tokens=total_tok,
                latency_ms=latency_ms,
                actual_cost_usd=0.0,
                list_price_equivalent_usd=list_usd,
                fallback_used=False,
            )
            self.telemetry.add(tel)
            self._log_call(tel, status="ok")
            return msg

        if not self.providers:
            raise AppError(
                code="LLM_NOT_CONFIGURED",
                message=(
                    "OPENROUTER_API_KEY and OPENROUTER_MODEL (or GROQ_API_KEY and GROQ_MODEL) "
                    "must be set in .env before using Genie chat."
                ),
                status_code=503,
                fix_hint="Configure OpenRouter or Groq credentials in .env.",
            )

        errors: list[str] = []
        for idx, spec in enumerate(self.providers):
            fallback_used = idx > 0
            chat_model = self._model_factory(spec)
            runnable: Any = (
                chat_model.bind_tools(self._bound_tools) if self._bound_tools else chat_model
            )

            # Up to 1 Retry-After retry on 429 when delay is short enough.
            for attempt in range(2):
                t0 = time.perf_counter()
                try:
                    raw_msg = await runnable.ainvoke(list(messages))
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    if not isinstance(raw_msg, AIMessage):
                        raise ValueError(f"Expected AIMessage, got {type(raw_msg).__name__}")
                    if getattr(raw_msg, "invalid_tool_calls", None):
                        raise ValueError(
                            f"Malformed tool call from {spec.name}/{spec.model}: "
                            f"{raw_msg.invalid_tool_calls}"
                        )
                    prompt_tok, comp_tok, total_tok = _extract_token_usage(raw_msg)
                    actual_usd, list_usd = _compute_cost_usd(
                        prompt_tok, comp_tok, is_free=spec.is_free_tier
                    )
                    tel = LlmCallTelemetry(
                        provider=spec.name,
                        model=spec.model,
                        mode=self.mode,
                        prompt_tokens=prompt_tok,
                        completion_tokens=comp_tok,
                        total_tokens=total_tok,
                        latency_ms=latency_ms,
                        actual_cost_usd=actual_usd,
                        list_price_equivalent_usd=list_usd,
                        fallback_used=fallback_used,
                    )
                    self.telemetry.add(tel)
                    self._log_call(tel, status="ok")
                    if self.mode == "record":
                        _save_recording(
                            self.record_path,
                            fp,
                            {
                                "provider": spec.name,
                                "model": spec.model,
                                "response": _serialize_ai_message(raw_msg),
                            },
                        )
                    return raw_msg
                except Exception as exc:
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    safe_err = redact_secrets(str(exc), self._secrets)
                    tel_err = LlmCallTelemetry(
                        provider=spec.name,
                        model=spec.model,
                        mode=self.mode,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        latency_ms=latency_ms,
                        actual_cost_usd=0.0,
                        list_price_equivalent_usd=0.0,
                        fallback_used=fallback_used,
                    )
                    self._log_call(tel_err, status="error", error_detail=safe_err)

                    status_code = _extract_status_code(exc)
                    retry_after = extract_retry_after_seconds(exc)
                    if (
                        attempt == 0
                        and status_code == 429
                        and retry_after is not None
                        and retry_after <= self.max_retry_after_seconds
                    ):
                        await self._sleep(retry_after)
                        continue

                    errors.append(f"{spec.name} ({spec.model}): {safe_err[:120]}")
                    if not _is_retryable_or_fallback_error(exc) and idx == len(self.providers) - 1:
                        break
                    break

        quota_exhausted = any("429" in err or "quota" in err.lower() for err in errors)
        msg = (
            "AI model quota is exhausted or rate-limited across all configured providers right now. "
            "No order was placed."
            if quota_exhausted
            else (
                "All configured AI model providers failed or are rate-limited right now. "
                "No order was placed."
            )
        )
        raise AppError(
            code="LLM_UNAVAILABLE",
            message=msg,
            status_code=503,
            fix_hint="Retry shortly or verify OPENROUTER_API_KEY / GROQ_API_KEY in .env.",
            details={
                "providers_tried": [p.name for p in self.providers],
                "quota_exhausted": quota_exhausted,
                "errors": errors,
            },
        )


def build_model_router(
    *,
    settings: Settings | None = None,
    telemetry: TurnTelemetryAccumulator | None = None,
    model_factory: Callable[[ProviderSpec], BaseChatModel] | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> ResilientModelRouter:
    """Create a ResilientModelRouter from application Settings."""
    cfg = settings or get_settings()
    providers = configured_providers(cfg)
    mode = (cfg.llm_mode or "live").strip().lower()
    if mode not in ("live", "record", "replay"):
        mode = "live"
    if mode != "replay" and not providers:
        raise AppError(
            code="LLM_NOT_CONFIGURED",
            message=(
                "OPENROUTER_API_KEY and OPENROUTER_MODEL (or GROQ_API_KEY and GROQ_MODEL) "
                "must be set in .env before using Genie chat."
            ),
            status_code=503,
            fix_hint="Copy .env.example to .env and add your OpenRouter or Groq credentials.",
        )
    return ResilientModelRouter(
        providers=providers,
        mode=mode,
        record_path=Path(cfg.llm_record_path),
        max_retry_after_seconds=cfg.llm_max_retry_after_seconds,
        timeout_seconds=cfg.llm_timeout_seconds,
        model_factory=model_factory,
        sleep_fn=sleep_fn,
        telemetry=telemetry,
        secrets_to_mask=cfg.secret_values(),
    )
