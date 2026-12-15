"""Configuration, read once at start from environment variables (doc 2, section 14)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "change-me-dev-only"  # noqa: S105 - the guard below refuses it in prod
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def is_serverless() -> bool:
    """True on Vercel (and similar hosts): read-only disk, no background worker in the web process."""
    return bool(os.environ.get("VERCEL") or os.environ.get("LB_SERVERLESS"))


# Serverless hosts only allow writing under /tmp.
_VAR = Path("/tmp/leadbeast") if is_serverless() else PROJECT_ROOT / "var"  # noqa: S108


class ConfigError(RuntimeError):
    """A required setting is missing or unsafe. The app must not start."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LB_", env_file=".env", extra="ignore")

    environment: str = Field(default="dev", pattern="^(test|dev|prod)$")
    database_url: str = ""
    # The owner role runs migrations; the app itself connects with the limited role.
    migration_database_url: str = ""
    app_db_password: str = "leadbeast_app"  # noqa: S105 - dev default, guarded in prod
    app_db_role: str = Field(default="leadbeast_app", pattern="^[a-z_][a-z0-9_]{0,40}$")
    secret_key: str = DEFAULT_SECRET_KEY
    pack_dir: Path = PROJECT_ROOT / "packs"
    handoff_dir: Path = _VAR / "handoffs"
    monthly_spend_cap: float = 0.0
    # Decision D1: the AI bot stays Off until the owner decides.
    ai_bot_allowed: bool = False
    # Run jobs inside the web process instead of the worker (local use and tests).
    inline_jobs: bool = False
    user_agent: str = "LeadBeastLite/1.0 (+local business research; respects robots.txt)"
    http_timeout: float = 15.0

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if not self.database_url:
            raise ConfigError("LB_DATABASE_URL is not set. Set it to the PostgreSQL URL.")
        if self.environment == "prod":
            if self.secret_key == DEFAULT_SECRET_KEY or len(self.secret_key) < 32:
                raise ConfigError("LB_SECRET_KEY is the default or too short. Set a random value of 32+ characters.")
            if self.app_db_password == "leadbeast_app":  # noqa: S105
                raise ConfigError("LB_APP_DB_PASSWORD is the default. Set a real password in prod.")
        return self

    @property
    def owner_database_url(self) -> str:
        return self.migration_database_url or self.database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
