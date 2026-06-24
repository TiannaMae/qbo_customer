from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    intuit_client_id: str
    intuit_client_secret: str
    intuit_redirect_uri: str = "http://localhost:8000/callback"
    qbo_base_url: str = "https://sandbox-quickbooks.api.intuit.com"
    intuit_auth_base: str = "https://appcenter.intuit.com/connect/oauth2"
    intuit_token_url: str = (
        "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
    )
    intuit_revoke_url: str = (
        "https://developer.api.intuit.com/v2/oauth2/tokens/revoke"
    )
    encryption_key: str
    hub_api_key: str

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()  # type: ignore[call-arg]
