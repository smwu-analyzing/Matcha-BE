from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.schemas.routes import RouteDestinationRequest


class ExitRecommendationRequest(BaseModel):
    performance_id: int = Field(ge=1, description="내부 공연 회차 식별자")
    destination: RouteDestinationRequest
    train_departure_at: AwareDatetime | None = Field(
        default=None,
        description="기차 출발 시각(시간대 포함). 기차를 타면 destination에 기차 출발역 좌표를 넣습니다.",
    )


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
    train_departure_at: datetime | None
    exit_estimate: dict
    risk: Literal["safe", "caution", "warn", "danger", "unknown"]
    limited_by: Literal["last_train", "train"] | None
    latest_leave_at: datetime | None
    recommended_exit_at: datetime | None
    last_train: LastTrainResponse
    route: list[ReturnRouteLegResponse]
