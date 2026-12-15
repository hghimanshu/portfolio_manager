"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for Investment OS.

    All secrets must come from environment variables or a secret store.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    api_admin_token: str = Field(default="", alias="API_ADMIN_TOKEN")
    field_encryption_key: str = Field(default="", alias="FIELD_ENCRYPTION_KEY")

    database_url: str = Field(
        default="postgresql+psycopg://investment_os:investment_os@localhost:5432/investment_os",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        alias="REDIS_URL",
    )

    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_allowed_user_ids_raw: str = Field(default="", alias="TELEGRAM_ALLOWED_USER_IDS")

    llm_primary_provider: str = Field(default="anthropic", alias="LLM_PRIMARY_PROVIDER")
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    anthropic_primary_model: str = Field(default="claude-sonnet-4-6", alias="ANTHROPIC_PRIMARY_MODEL")
    anthropic_fast_model: str = Field(default="claude-haiku-4-5-20251001", alias="ANTHROPIC_FAST_MODEL")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_primary_model: str = Field(default="gemini-3-flash-preview", alias="GEMINI_PRIMARY_MODEL")
    gemini_fast_model: str = Field(default="gemini-3-flash-preview", alias="GEMINI_FAST_MODEL")
    ollama_base_url: str = Field(default="http://localhost:11434", alias="OLLAMA_BASE_URL")

    market_data_provider: str = Field(default="finnhub", alias="MARKET_DATA_PROVIDER")
    finnhub_api_key: str = Field(default="", alias="FINNHUB_API_KEY")
    fmp_api_key: str = Field(default="", alias="FMP_API_KEY")
    alpha_vantage_api_key: str = Field(default="", alias="ALPHA_VANTAGE_API_KEY")
    fred_api_key: str = Field(default="", alias="FRED_API_KEY")
    sec_edgar_user_agent: str = Field(
        default="InvestmentOS contact@example.com",
        alias="SEC_EDGAR_USER_AGENT",
    )

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, v: str) -> str:
        return v.upper()

    @property
    def allowed_telegram_user_ids(self) -> set[int]:
        """Parse comma-separated Telegram numeric user IDs."""
        if not self.telegram_allowed_user_ids_raw.strip():
            return set()
        result: set[int] = set()
        for part in self.telegram_allowed_user_ids_raw.split(","):
            stripped = part.strip()
            if stripped:
                result.add(int(stripped))
        return result


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
