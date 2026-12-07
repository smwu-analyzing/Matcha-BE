from functools import lru_cache

from pydantic import Field, SecretStr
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
    cors_allowed_origins: str = ""
    database_url: str = (
        "postgresql+psycopg://matcha:matcha@127.0.0.1:5432/matcha"
    )
    test_database_url: str = (
        "postgresql+psycopg://matcha:matcha@127.0.0.1:5433/matcha_test"
    )
    kakao_rest_api_key: str = ""
    kakao_local_api_base_url: str = "https://dapi.kakao.com"
    kakao_place_search_timeout_seconds: float = 5.0
    kakao_transit_api_base_url: str = "https://dapi.kakao.com"
    kakao_transit_timeout_seconds: float = 8.0
    kakao_mobility_api_base_url: str = "https://apis-navi.kakaomobility.com"
    kakao_mobility_timeout_seconds: float = 8.0
    odsay_api_key: str = ""
    odsay_api_base_url: str = "https://api.odsay.com/v1/api"
    odsay_timeout_seconds: float = 8.0
    odsay_cache_ttl_seconds: float = Field(default=43200.0, ge=0)
    odsay_cache_max_entries: int = Field(default=256, ge=1, le=10000)
    kopis_api_key: str = ""
    kopis_import_api_key: str = ""
    kopis_api_base_url: str = "https://kopis.or.kr/openApi/restful"
    kopis_api_timeout_seconds: float = 5.0
    kopis_artist_search_candidate_limit: int = Field(default=20, ge=1, le=100)
    kopis_detail_cache_ttl_seconds: float = Field(default=1800.0, ge=0)
    kopis_detail_cache_max_entries: int = Field(default=500, ge=1)
    kopis_upcoming_cache_ttl_seconds: float = Field(default=900.0, ge=0)
    kopis_artist_detail_concurrency: int = Field(default=5, ge=1, le=20)
    kopis_artist_aliases: dict[str, list[str]] = Field(default_factory=dict)
    firebase_project_id: str = ""
    firebase_service_account_json: SecretStr | None = None
    notification_dispatch_batch_size: int = Field(default=100, ge=1, le=500)
    notification_retry_delay_seconds: int = Field(default=60, ge=1, le=3600)
    notification_claim_timeout_seconds: int = Field(default=300, ge=30, le=3600)
    debug: bool = False

    def get_cors_allowed_origins(self) -> list[str]:
        """Return unique browser origins configured as a comma-separated value."""
        origins: list[str] = []
        for value in self.cors_allowed_origins.split(","):
            origin = value.strip().rstrip("/")
            if origin and origin not in origins:
                origins.append(origin)
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
