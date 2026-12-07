from datetime import datetime
from typing import Literal

from pydantic import BaseModel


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
