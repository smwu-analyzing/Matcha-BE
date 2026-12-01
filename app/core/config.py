from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Matcha API"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    database_url: str = (
        "postgresql+psycopg://matcha:matcha@localhost:5432/matcha"
    )
    test_database_url: str = (
        "postgresql+psycopg://matcha:matcha@localhost:5433/matcha_test"
    )
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
