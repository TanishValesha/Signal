from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Database
    database_url: str

    # App
    app_env: str = "development"
    app_secret_key: str

    # Stripe
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""

    # Slack
    slack_bot_token: str = ""

    # HubSpot
    hubspot_access_token: str = ""

    # PostHog
    posthog_api_key: str = ""
    posthog_project_id: str = ""

    # Intercom
    intercom_access_token: str = ""

    # Zendesk
    zendesk_email: str = ""
    zendesk_api_token: str = ""
    zendesk_subdomain: str = ""


@lru_cache()
def get_settings() -> Settings:
    return Settings()
