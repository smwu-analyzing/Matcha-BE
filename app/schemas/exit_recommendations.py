from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.routes import RouteDestinationRequest


class ExitRecommendationRequest(BaseModel):
    performance_id: int = Field(ge=1, description="내부 공연 회차 식별자")
    destination: RouteDestinationRequest


class LastTrainResponse(BaseModel):
    status: Literal["available", "missed", "unknown"]
    reason: str | None
    boarding_station: str | None
    station_arrival_at: datetime | None
    last_departure_at: datetime | None


class ReturnRouteLegResponse(BaseModel):
    mode: Literal["walk", "subway", "transfer", "bus"]
    minutes: int | None = None
    line_name: str | None = None
    start_name: str | None = None
    end_name: str | None = None
    departure_time: str | None = None
    arrival_time: str | None = None


class ExitRecommendationResponse(BaseModel):
    performance_id: int
    destination: RouteDestinationRequest
    exit_estimate: dict
    risk: Literal["safe", "caution", "warn", "danger", "unknown"]
    latest_leave_at: datetime | None
    recommended_exit_at: datetime | None
    last_train: LastTrainResponse
    route: list[ReturnRouteLegResponse]
