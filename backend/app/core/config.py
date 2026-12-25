from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Typed application settings loaded from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_timezone: str = "UTC"
    default_currency: str = "USD"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,https://clarifysql-ui.onrender.com"

    # Database configuration
    database_url: str = ""
    database_sqlite_path: str = "data/demo_analytics.sqlite"
    audit_sqlite_path: str = "data/app_state.sqlite"
    db_statement_timeout_seconds: int = Field(default=10, ge=1, le=60)
    db_max_rows: int = Field(default=100, ge=1, le=1000)
    db_approved_schemas: str = "public"
    db_approved_tables: str = "customers,orders,payments"
    db_sensitive_columns: str = "customers.email"

    # LLM provider settings
    llm_provider: Literal["mock", "gemini", "openai", "groq"] = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    llm_timeout_seconds: int = Field(default=20, ge=3, le=120)
    llm_max_prompt_chars: int = Field(default=16000, ge=2000, le=64000)

    # Rate limit
    rate_limit_per_minute: int = Field(default=60, ge=5, le=600)

    @property
    def db_backend(self) -> Literal["postgres", "sqlite"]:
        return "postgres" if self.database_url.strip().startswith(("postgres://", "postgresql://")) else "sqlite"

    @property
    def resolved_sqlite_path(self) -> Path:
        p = Path(self.database_sqlite_path)
        return p if p.is_absolute() else (BACKEND_DIR / p)

    @property
    def resolved_audit_sqlite_path(self) -> Path:
        p = Path(self.audit_sqlite_path)
        return p if p.is_absolute() else (BACKEND_DIR / p)

    @property
    def approved_schemas(self) -> list[str]:
        return [s.strip().lower() for s in self.db_approved_schemas.split(",") if s.strip()]

    @property
    def approved_tables(self) -> list[str]:
        return [t.strip().lower() for t in self.db_approved_tables.split(",") if t.strip()]

    @property
    def sensitive_columns(self) -> set[str]:
        return {c.strip().lower() for c in self.db_sensitive_columns.split(",") if c.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def has_api_key(self, provider: str) -> bool:
        if provider == "mock":
            return True
        if provider == "gemini":
            return bool(self.gemini_api_key.strip())
        if provider == "openai":
            return bool(self.openai_api_key.strip())
        if provider == "groq":
            return bool(self.groq_api_key.strip())
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
