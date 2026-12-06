from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class PointResponse(BaseModel):
    latitude: float
    longitude: float


class VenueSummaryResponse(BaseModel):
    id: int
    name: str
    address: str
    location: PointResponse
    kopis_venue_id: str | None
    default_exit_min: int | None


class VenueDetailResponse(VenueSummaryResponse):
    created_at: datetime
    updated_at: datetime


class PerformanceResponse(BaseModel):
    id: int
    artist_name: str
    concert_name: str
    performance_type: str
    performance_date: date
    scheduled_start_at: datetime
    official_runtime_min: int | None
    show_sequence: int | None
    kopis_id: str | None
    status: str
    venue: VenueSummaryResponse


class ExitEstimateResponse(BaseModel):
    p50_end_time: datetime
    p80_end_time: datetime
    p90_end_time: datetime
    default_exit_min: int | None
    estimated_exit_at: datetime | None
    prediction_method: str
    same_tour_history_exists: bool
    model_version: str
    note: str


class PerformanceAIInputResponse(BaseModel):
    artist: str = Field(description="AI 학습 기준 아티스트명")
    artist_source: Literal["model_alias"]
    tour_name: str = Field(description="AI 학습 기준 투어명")
    tour_name_source: Literal[
        "bracket", "colon", "comma", "concert_name", "training_alias"
    ]
    concert_type: Literal["concert", "fancon", "fanmeeting"]
    tour_show_sequence: int = Field(description="전체 일정 기준 회차 순번")
    tour_show_total: int = Field(description="전체 일정의 총 회차 수")
    is_final_show: bool = Field(description="전체 일정의 마지막 회차 여부")
    kopis_synced_at: datetime


class PerformanceDetailResponse(PerformanceResponse):
    exit_estimate: ExitEstimateResponse | None = None
    ai_input: PerformanceAIInputResponse | None = None


class PerformanceResolveResponse(PerformanceResponse):
    ai_input: PerformanceAIInputResponse


class PerformanceListResponse(BaseModel):
    items: list[PerformanceResponse]
