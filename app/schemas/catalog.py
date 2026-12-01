from datetime import date, datetime

from pydantic import BaseModel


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


class PerformanceListResponse(BaseModel):
    items: list[PerformanceResponse]
