"""Application settings loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SQLITE_URL = "sqlite:///./data/twiggy_genie.db"


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use psycopg v3 driver explicitly."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = DEFAULT_SQLITE_URL
    app_env: str = "development"
    log_level: str = "INFO"
    timezone: str = "Asia/Kolkata"
    default_minutes_per_km: float = 4.0
    high_value_threshold_paise: int = 200_000
    delivery_fee_paise: int = 0
    confirmation_ttl_seconds: int = 300
    order_stage_seconds: str = "0,15,45,90,150"
    token_pepper: str = ""
    session_ttl_seconds: int = 604_800  # 7 days
    session_cookie_secure: bool = False
    auth_rate_limit: int = 20
    auth_rate_window_seconds: int = 60
    eval_token_rate_limit: int = 120
    eval_token_rate_window_seconds: int = 60
    mcp_server_url: str = ""
    port: int = 8000
    openrouter_api_key: str = ""
    openrouter_model: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    groq_api_key: str = ""
    groq_model: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_mode: str = "live"
    llm_record_path: str = "data/llm_recordings.json"
    llm_max_steps: int = 8
    llm_max_retry_after_seconds: float = 2.0
    llm_timeout_seconds: float = 30.0
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    cors_origin_regex: str = ""
    max_request_body_bytes: int = 131_072  # 128 KB limit against oversized payloads

    @property
    def normalized_database_url(self) -> str:
        return normalize_database_url(self.database_url)

    @property
    def cors_origin_list(self) -> list[str]:
        origins: list[str] = []
        for raw in self.cors_origins.split(","):
            origin = raw.strip().rstrip("/")
            # Never allow wildcard or null origins alongside allow_credentials=True.
            if not origin or origin in ("*", "null"):
                continue
            if origin.startswith(("http://", "https://")):
                origins.append(origin)
        return origins

    def secret_values(self) -> tuple[str, ...]:
        """Return configured non-empty secrets for log/error redaction."""
        return tuple(
            val for val in (self.openrouter_api_key, self.groq_api_key, self.token_pepper) if val
        )

    def __repr__(self) -> str:
        return (
            f"Settings(app_env={self.app_env!r}, timezone={self.timezone!r}, "
            f"llm_mode={self.llm_mode!r}, openrouter_model={self.openrouter_model!r})"
        )

    @property
    def effective_cookie_secure(self) -> bool:
        return self.session_cookie_secure or self.app_env.strip().lower() == "production"

    @property
    def effective_mcp_server_url(self) -> str:
        if self.mcp_server_url.strip():
            return self.mcp_server_url.strip()
        return f"http://127.0.0.1:{self.port}/mcp"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
