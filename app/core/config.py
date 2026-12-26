from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Tomato Live"
    environment: str = "development"
    database_url: str = "postgresql+asyncpg://tomato:tomato@localhost:5432/tomato_live"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    webhook_secret: str = ""
    webhook_tolerance_seconds: int = 300
    enable_eval_endpoints: bool = False
    dispatch_radius_km: float = 8.0
    rider_stale_seconds: int = 60
    offer_expiry_seconds: int = 30
    eta_speed_kmh: float = 24.0
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    login_rate_per_minute: int = 10
    order_rate_per_minute: int = 20
    location_rate_per_minute: int = 30
    support_rate_per_minute: int = 10
    admin_email: str = "admin@tomatolive.local"
    admin_password: str = ""

    @field_validator("database_url")
    @classmethod
    def normalize_db_url(cls, value: str) -> str:
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
