"""Application settings, read from environment variables or a local .env file."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    test_database_url: str | None = None
    business_timezone: str = "Asia/Kolkata"

    # Signs login tokens. Anyone who knows it can log in as any user.
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_expiry_minutes: int = Field(default=60, gt=0)

    # Shared with the payment gateway: proves a callback really came from it.
    payment_webhook_secret: SecretStr = Field(min_length=32)
    # Lets customers mark their own orders paid without paying, for demos only.
    # Off unless switched on, so a deploy that forgets this setting stays safe.
    simulated_gateway_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    """Load settings once and reuse them for the life of the process."""
    return Settings()
