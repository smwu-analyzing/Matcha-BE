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
        "postgresql+psycopg://matcha:matcha@127.0.0.1:5432/matcha"
    )
    test_database_url: str = (
        "postgresql+psycopg://matcha:matcha@127.0.0.1:5433/matcha_test"
    )
    kakao_rest_api_key: str = ""
    kakao_local_api_base_url: str = "https://dapi.kakao.com"
    kakao_place_search_timeout_seconds: float = 5.0
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
