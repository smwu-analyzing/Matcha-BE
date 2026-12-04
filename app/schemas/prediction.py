from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ConcertHistoryItem(BaseModel):
    artist: str = Field(min_length=1, max_length=100)
    concert_type: Literal["concert", "fancon", "fanmeeting"]
    tour_name: str = Field(min_length=1, max_length=255)
    concert_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    scheduled_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    show_sequence: int = Field(ge=1)
    is_final_show: bool
    elapsed_min: float = Field(gt=0)

    @field_validator("artist", "tour_name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("공백만 입력할 수 없습니다.")
        return value


class EndTimePredictionRequest(BaseModel):
    concert_type: Literal["concert", "fancon", "fanmeeting"]
    tour_name: str = Field(min_length=1, max_length=255)
    is_final_show: bool
    show_sequence: int | None = Field(default=None, ge=1)
    history: list[ConcertHistoryItem] = Field(default_factory=list)

    @field_validator("tour_name")
    @classmethod
    def strip_tour_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("투어명은 공백일 수 없습니다.")
        return value


class EndTimePredictionItem(BaseModel):
    concert_id: str | None
    p50_elapsed_min: float
    p80_elapsed_min: float
    p90_elapsed_min: float
    p50_end_time: datetime
    p80_end_time: datetime
    p90_end_time: datetime
    model_version: str
    prediction_method: str
    same_tour_history_exists: bool
    ml_weight: float


class EndTimePredictionResponse(BaseModel):
    performance_id: int
    artist_name: str
    concert_name: str
    venue_name: str
    default_exit_min: int | None
    prediction: EndTimePredictionItem
    note: str
