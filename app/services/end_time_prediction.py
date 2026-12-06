from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Performance, PerformanceAIInput, Venue
from matcha_ai.inference import predict_end_times

SEOUL = ZoneInfo("Asia/Seoul")


def _load(db: Session, performance_id: int) -> tuple[Performance, Venue] | None:
    row = db.execute(
        select(Performance, Venue)
        .join(Venue, Performance.venue_id == Venue.id)
        .where(Performance.id == performance_id)
    ).one_or_none()
    return None if row is None else (row[0], row[1])


def _predict(
    model,
    performance: Performance,
    venue: Venue,
    *,
    artist: str,
    tour_name: str,
    concert_type: str,
    show_sequence: int,
    is_final_show: bool,
) -> dict:
    start_at = performance.scheduled_start_at
    if start_at.tzinfo is None:
        start_at = start_at.replace(tzinfo=SEOUL)
    start_at = start_at.astimezone(SEOUL)

    concert = {
        "concert_id": str(performance.id),
        "artist": artist,
        "concert_type": concert_type,
        "tour_name": tour_name,
        "concert_date": start_at.date().isoformat(),
        "scheduled_start": start_at.strftime("%H:%M"),
        "show_sequence": show_sequence,
        "is_final_show": is_final_show,
    }
    if performance.official_runtime_min is not None:
        concert["official_runtime_min"] = performance.official_runtime_min

    prediction = predict_end_times(model, concert)[0]
    exit_min = venue.default_exit_min
    estimated_exit_at = None
    if exit_min is not None:
        p90 = datetime.fromisoformat(prediction["p90_end_time"])
        estimated_exit_at = (p90 + timedelta(minutes=exit_min)).isoformat()

    return {
        "p50_end_time": prediction["p50_end_time"],
        "p80_end_time": prediction["p80_end_time"],
        "p90_end_time": prediction["p90_end_time"],
        "default_exit_min": exit_min,
        "estimated_exit_at": estimated_exit_at,
        "prediction_method": prediction["prediction_method"],
        "same_tour_history_exists": prediction["same_tour_history_exists"],
        "model_version": prediction["model_version"],
        "note": (
            "estimated_exit_at은 P90 종료 시각에 공연장 기본 퇴장 소요 시간을 더한 보수적 기준입니다."
        ),
    }


def predict_resolved_end_time(
    db: Session, *, performance_id: int, model
) -> dict | None:
    loaded = _load(db, performance_id)
    ai_input = db.get(PerformanceAIInput, performance_id)
    if loaded is None or ai_input is None:
        return None
    performance, venue = loaded
    return _predict(
        model,
        performance,
        venue,
        artist=ai_input.artist,
        tour_name=ai_input.tour_name,
        concert_type=ai_input.concert_type,
        show_sequence=ai_input.tour_show_sequence,
        is_final_show=ai_input.is_final_show,
    )
