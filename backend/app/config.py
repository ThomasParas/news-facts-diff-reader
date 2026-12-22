from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
_ENV_FILE = None if os.environ.get("NFD_DISABLE_ENV_FILE") else BACKEND_DIR.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore", env_ignore_empty=True)

    database_url: str = f"sqlite:///{BACKEND_DIR / 'data' / 'reader.db'}"
    frontend_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]

    # LLM
    llm_provider: str = "mock"
    llm_model: str | None = None
    llm_effort: str | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"

    # Spending. Paid providers stay locked until the owner opts in.
    allow_paid_api_runs: bool = False
    max_cost_per_run_usd: float = 0.50
    price_input_per_mtok: float | None = None
    price_output_per_mtok: float | None = None

    # Feeds
    feed_user_agent: str = "NewsFactDiffReader/0.1 (self-hosted RSS reader)"
    feed_timeout_seconds: float = 15
    feed_min_interval_minutes: int = 15
    feed_host_delay_seconds: float = 1.0
    feed_max_entries: int = 25


@lru_cache
def get_settings() -> Settings:
    return Settings()
