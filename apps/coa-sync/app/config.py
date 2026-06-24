"""Application settings loaded from environment / .env file."""
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Hub connection (replaces direct QBO OAuth)
    hub_url: str = "http://localhost:8000"
    hub_api_key: str = ""

    # QBO API base (still needed for direct API calls after getting token from hub)
    qbo_environment: str = "sandbox"

    # Branding
    app_name: str = "COA Sync"

    @property
    def qbo_api_base(self) -> str:
        if self.qbo_environment == "production":
            return "https://quickbooks.api.intuit.com/v3"
        return "https://sandbox-quickbooks.api.intuit.com/v3"


@lru_cache
def get_settings() -> Settings:
    return Settings()
