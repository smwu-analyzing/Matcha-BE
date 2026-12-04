from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class RouteDestinationRequest(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    name: str = Field(default="목적지", min_length=1, max_length=100)


class DrivingRouteSummary(BaseModel):
    distance_m: int
    duration_sec: int
    taxi_fare: int | None = None
    toll_fare: int | None = None


class DrivingRouteResponse(BaseModel):
    provider: Literal["kakao_mobility"]
    departure_at: datetime
    arrival_estimate_at: datetime
    origin_name: str
    destination_name: str
    origin: dict[str, float]
    destination: dict[str, float]
    summary: DrivingRouteSummary
    route_points: list[list[float]]
    navigation_url: str
    note: str


class PerformanceRouteResponse(BaseModel):
    performance_id: int
    exit_estimate: dict
    route: DrivingRouteResponse
