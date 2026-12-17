"""Application settings, read from environment variables or a local .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    test_database_url: str | None = None
    business_timezone: str = "Asia/Kolkata"


@lru_cache
def get_settings() -> Settings:
    """Load settings once and reuse them for the life of the process."""
    return Settings()
