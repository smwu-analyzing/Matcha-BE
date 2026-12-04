from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Performance, Venue
from matcha_ai.inference import predict_end_times

SEOUL = ZoneInfo("Asia/Seoul")


def predict_performance_end_time(
    db: Session, *, performance_id: int, tour_name: str,
    concert_type: str, is_final_show: bool, model
) -> dict | None:
    """기존 공연 상세/경로 처리 흐름에서 내부적으로 모델을 호출한다."""
    row = db.execute(
        select(Performance, Venue)
        .join(Venue, Performance.venue_id == Venue.id)
        .where(Performance.id == performance_id)
    ).one_or_none()
    if row is None:
        return None

    performance, venue = row
    start_at = performance.scheduled_start_at
    if start_at.tzinfo is None:
        start_at = start_at.replace(tzinfo=SEOUL)
    start_at = start_at.astimezone(SEOUL)

    if performance.show_sequence is None:
        raise ValueError("공연 회차(show_sequence)가 DB에 없습니다.")

    concert = {
        "concert_id": str(performance.id),
        "artist": performance.artist_name,
        "concert_type": concert_type,
        "tour_name": tour_name,
        "concert_date": start_at.date().isoformat(),
        "scheduled_start": start_at.strftime("%H:%M"),
        "show_sequence": performance.show_sequence,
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
        "last_train_exit_time": (
            "estimated_exit_at은 P90 종료 시각에 공연장 기본 퇴장 소요 시간을 더한 보수적 기준입니다."
        ),
    }
