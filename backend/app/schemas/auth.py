"""Pydantic schemas for eval token, signup, login, session info, and logout."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from backend.app.core.safety import Diet, normalize_allergen


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned or "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
        raise ValueError("Please enter a valid email address.")
    local, domain = cleaned.split("@", 1)
    if not local or not domain or " " in cleaned:
        raise ValueError("Please enter a valid email address.")
    return cleaned


def _normalize_allergen_list(value: list[str]) -> list[str]:
    seen: list[str] = []
    for item in value:
        cleaned = item.strip()
        if not cleaned:
            raise ValueError("allergen must not be blank")
        canonical = normalize_allergen(cleaned)
        if canonical not in seen:
            seen.append(canonical)
    return seen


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
        return _normalize_allergen_list(value)


class EvalTokenResponse(BaseModel):
    token: str


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=120)
    city: str = Field(default="Bengaluru", min_length=1, max_length=64)
    address: str = Field(default="", max_length=500)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=32)
    budget: int = Field(default=500, gt=0, le=1_000_000)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def _valid_password(cls, value: str) -> str:
        if not value.strip() or len(value) < 8:
            raise ValueError("Password must be at least 8 characters.")
        return value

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
        return _normalize_allergen_list(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        return _normalize_email(value)


class UserProfileOut(BaseModel):
    user_id: str
    email: str
    display_name: str | None = None
    city: str
    address: str
    diet: Diet
    allergens: list[str]
    default_budget_paise: int
    is_eval: bool = False


class AuthSessionResponse(BaseModel):
    user: UserProfileOut
    csrf_token: str


class LogoutResponse(BaseModel):
    ok: bool = True
    message: str = "Logged out."
