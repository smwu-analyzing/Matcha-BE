from typing import Literal

from pydantic import BaseModel, Field


class TransitLocationResponse(BaseModel):
    name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class TransitFareResponse(BaseModel):
    value: int | None = Field(default=None, ge=0)
    minimum: int | None = Field(default=None, ge=0)
    maximum: int | None = Field(default=None, ge=0)


class TransitStopResponse(BaseModel):
    name: str


class TransitVehicleResponse(BaseModel):
    name: str
    type: str


class TransitStepResponse(BaseModel):
    mode: Literal["bus", "subway", "walking"]
    guidance: str
    distance_m: int = Field(ge=0)
    duration_sec: int = Field(ge=0)
    stops: list[TransitStopResponse]
    vehicles: list[TransitVehicleResponse]
    route_points: list[list[float]]


class TransitRouteResponse(BaseModel):
    mode: Literal["bus", "subway", "bus_and_subway"]
    total_distance_m: int = Field(ge=0)
    total_duration_sec: int = Field(ge=0)
    transfers: int = Field(ge=0)
    fare: TransitFareResponse
    steps: list[TransitStepResponse]


class TransitRouteCountsResponse(BaseModel):
    total: int = Field(ge=0)
    bus: int = Field(ge=0)
    subway: int = Field(ge=0)
    bus_and_subway: int = Field(ge=0)


class PublicTransitRoutesResponse(BaseModel):
    provider: Literal["kakao_map"]
    origin: TransitLocationResponse
    destination: TransitLocationResponse
    counts: TransitRouteCountsResponse
    routes: list[TransitRouteResponse]
    landing_url: str
    timetable_validated: Literal[False] = False
    note: str
