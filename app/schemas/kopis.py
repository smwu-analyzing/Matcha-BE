from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class KopisPerformanceSearchItemResponse(BaseModel):
    kopis_id: str
    concert_name: str
    start_date: date
    end_date: date
    venue_name: str
    genre: str | None
    status: str
    poster_url: str | None


class KopisPerformanceSearchMetaResponse(BaseModel):
    date_from: date
    date_to: date
    page: int
    size: int
    has_next: bool
    search_by: Literal["performance", "artist"]
    status: Literal["upcoming", "ongoing"]
    scanned_count: int
    partial: bool


class KopisPerformanceSearchResponse(BaseModel):
    items: list[KopisPerformanceSearchItemResponse]
    meta: KopisPerformanceSearchMetaResponse


class KopisUpcomingPerformanceMetaResponse(BaseModel):
    date_from: date
    date_to: date
    limit: int
    source: Literal["kopis"] = "kopis"


class KopisUpcomingPerformanceResponse(BaseModel):
    items: list[KopisPerformanceSearchItemResponse]
    meta: KopisUpcomingPerformanceMetaResponse


class KopisPerformanceSessionResponse(BaseModel):
    sequence: int
    scheduled_start_at: datetime | None


class KopisPerformanceDateSessionsResponse(BaseModel):
    performance_date: date
    sessions: list[KopisPerformanceSessionResponse]


class KopisUpcomingPerformanceDetailResponse(
    KopisPerformanceSearchItemResponse
):
    artist_names: list[str]
    runtime_min: int | None
    schedule_text: str | None
    available_dates: list[KopisPerformanceDateSessionsResponse]


class KopisPerformanceImportRequest(BaseModel):
    kopis_id: str = Field(
        min_length=1,
        max_length=50,
        description="KOPIS 공연 식별자",
        examples=["PF123456"],
    )
    artist_name: str = Field(
        min_length=1,
        max_length=100,
        description="내부 공연 회차에 저장할 아티스트명",
        examples=["샘플 아이돌"],
    )
    scheduled_start_at: datetime = Field(
        description="가져올 회차의 시작 시각. 시간대 오프셋 필수",
        examples=["2026-12-10T19:00:00+09:00"],
    )
    show_sequence: int | None = Field(
        default=None,
        ge=1,
        description="같은 날짜에 여러 회차가 있을 때의 회차 번호",
        examples=[1],
    )

    @field_validator("kopis_id", "artist_name")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("공백으로만 구성될 수 없습니다.")
        return normalized

    @field_validator("scheduled_start_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("시간대 오프셋이 필요합니다.")
        return value


class PerformanceResolveRequest(BaseModel):
    kopis_id: str = Field(
        min_length=1,
        max_length=50,
        description="KOPIS 공연 식별자",
        examples=["PF123456"],
    )
    scheduled_start_at: datetime = Field(
        description="선택한 회차의 시작 시각",
        examples=["2026-12-12T18:00:00+09:00"],
    )

    @field_validator("kopis_id")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("공백으로만 구성될 수 없습니다.")
        return normalized

    @field_validator("scheduled_start_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("시간대 오프셋이 필요합니다.")
        return value
