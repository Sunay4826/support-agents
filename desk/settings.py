"""Settings from environment variables, with defaults that work on a laptop."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    database_url: str = "postgresql://desk:desk@localhost:5432/desk"
    redis_url: str = "redis://localhost:6379/0"
    chroma_url: str = "http://localhost:8001"
    api_token: str = "demo-token"

    # With no key set, a small scripted model answers, so the whole system runs for free.
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    demo_delay_seconds: float = 0.5  # the scripted model pauses, so you can watch the steps
    openai_model: str = "gpt-6-luna"
    anthropic_model: str = "claude-haiku-5-5"

    embeddings: Literal["local", "words"] = "local"

    auto_refund_limit_paise: int = 2_000_00  # ₹2,000 per customer in 30 days
    refund_window_days: int = 30
    max_llm_calls: int = 12  # per customer message; after that a person takes over


settings = Settings()
