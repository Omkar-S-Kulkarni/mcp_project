"""Pydantic schemas for auth and eval token endpoints (GUIDE §3)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from backend.app.core.safety import Diet, normalize_allergen


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=32)
    city: str = Field(min_length=1, max_length=64)
    budget: int = Field(default=500, gt=0, le=1_000_000)

    @field_validator("city")
    @classmethod
    def _strip_city(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("city must not be blank")
        return cleaned

    @field_validator("allergens")
    @classmethod
    def _normalize_allergens(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            cleaned = item.strip()
            if not cleaned:
                raise ValueError("allergen must not be blank")
            canonical = normalize_allergen(cleaned)
            if canonical not in seen:
                seen.append(canonical)
        return seen


class EvalTokenResponse(BaseModel):
    token: str
