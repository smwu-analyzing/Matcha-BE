from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.clients.kopis import KopisPerformanceDetail, KopisVenueDetail
from app.core.exceptions import APIError
from app.models import Performance, PerformanceAIInput, Venue
from app.schemas.catalog import PerformanceAIInputResponse, PerformanceResolveResponse
from app.services.ai_inputs import (
    AIInputError,
    apply_training_tour_alias,
    locate_session,
    normalize_artist,
    normalize_concert_type,
    normalize_tour_name,
    parse_strict_schedule,
)
from app.services.catalog import get_performance
from app.services.kopis_import import (
    SEOUL,
    _performance_status,
    _performance_type,
    _upsert_source_record,
    _upsert_venue,
)
from app.services.kopis_schedule import (
    parse_kopis_artist_names,
    parse_kopis_runtime_minutes,
)

SUPPORTED_GENRE = "대중음악"
RESOLVABLE_STATUSES = {"공연예정", "공연중"}


@dataclass(frozen=True)
class Resolution:
    start_at: datetime
    day_session_sequence: int
    ai_input: dict
    sessions: tuple[datetime, ...] = ()


def ai_input_response(row: PerformanceAIInput) -> PerformanceAIInputResponse:
    return PerformanceAIInputResponse(
        artist=row.artist,
        artist_source=row.artist_source,
        tour_name=row.tour_name,
        tour_name_source=row.tour_name_source,
        concert_type=row.concert_type,
        tour_show_sequence=row.tour_show_sequence,
        tour_show_total=row.tour_show_total,
        is_final_show=row.is_final_show,
        kopis_synced_at=row.kopis_synced_at,
    )


def get_ai_input(db: Session, performance_id: int) -> PerformanceAIInputResponse | None:
    row = db.get(PerformanceAIInput, performance_id)
    return ai_input_response(row) if row is not None else None


def find_fresh_resolution(
    session_factory: sessionmaker[Session],
    *,
    kopis_id: str,
    scheduled_start_at: datetime,
    max_age_seconds: float,
) -> PerformanceResolveResponse | None:
    with session_factory() as db:
        row = db.execute(
            select(Performance.id, PerformanceAIInput)
            .join(
                PerformanceAIInput, PerformanceAIInput.performance_id == Performance.id
            )
            .where(
                Performance.kopis_id == kopis_id,
                Performance.scheduled_start_at == scheduled_start_at.astimezone(SEOUL),
            )
        ).one_or_none()
        if row is None:
            return None
        performance_id, ai_input = row
        age = datetime.now(UTC) - ai_input.kopis_synced_at
        if age > timedelta(seconds=max_age_seconds):
            return None
        return _resolve_response(db, performance_id, ai_input)


def venue_exists(session_factory: sessionmaker[Session], kopis_venue_id: str) -> bool:
    with session_factory() as db:
        return (
            db.scalar(select(Venue.id).where(Venue.kopis_venue_id == kopis_venue_id))
            is not None
        )


def build_resolution(
    detail: KopisPerformanceDetail, scheduled_start_at: datetime
) -> Resolution:
    if detail.genre != SUPPORTED_GENRE:
        raise AIInputError(
            "UNSUPPORTED_PERFORMANCE_GENRE",
            "대중음악 공연만 종료 시각을 분석할 수 있습니다.",
            {"genre": detail.genre},
        )
    if detail.status not in RESOLVABLE_STATUSES:
        raise AIInputError(
            "PERFORMANCE_NOT_AVAILABLE",
            "공연예정 또는 공연중인 공연만 선택할 수 있습니다.",
            {"status": detail.status},
        )

    sessions = parse_strict_schedule(
        start_date=detail.start_date,
        end_date=detail.end_date,
        schedule=detail.schedule,
    )
    session = locate_session(sessions, scheduled_start_at)
    artist = normalize_artist(
        concert_name=detail.concert_name,
        cast_names=parse_kopis_artist_names(detail.cast),
    )
    tour = apply_training_tour_alias(
        artist.value, normalize_tour_name(detail.concert_name)
    )
    return Resolution(
        start_at=session.start_at,
        day_session_sequence=session.day_session_sequence,
        ai_input={
            "artist": artist.value,
            "artist_source": artist.source,
            "tour_name": tour.value,
            "tour_name_source": tour.source,
            "concert_type": normalize_concert_type(detail.concert_name),
            "tour_show_sequence": session.tour_show_sequence,
            "tour_show_total": session.tour_show_total,
            "is_final_show": session.is_final_show,
            "schedule_text": detail.schedule or "",
        },
        sessions=tuple(sessions),
    )


def to_api_error(error: AIInputError, *, kopis_id: str) -> APIError:
    return APIError(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=error.code,
        message=error.message,
        details={"kopis_id": kopis_id, **error.details},
    )


def persist_resolution(
    session_factory: sessionmaker[Session],
    *,
    detail: KopisPerformanceDetail,
    venue_detail: KopisVenueDetail | None,
    resolution: Resolution,
) -> tuple[PerformanceResolveResponse, bool]:
    with session_factory() as db:
        try:
            return _persist(
                db, detail=detail, venue_detail=venue_detail, resolution=resolution
            )
        except IntegrityError:
            db.rollback()
            return _persist(
                db, detail=detail, venue_detail=venue_detail, resolution=resolution
            )


def _persist(
    db: Session,
    *,
    detail: KopisPerformanceDetail,
    venue_detail: KopisVenueDetail | None,
    resolution: Resolution,
) -> tuple[PerformanceResolveResponse, bool]:
    fetched_at = datetime.now(UTC)
    if venue_detail is not None:
        venue = _upsert_venue(db, detail=venue_detail)
        db.flush()
    else:
        venue = db.scalar(select(Venue).where(Venue.kopis_venue_id == detail.venue_id))
        if venue is None:
            raise RuntimeError("venue disappeared before resolve could be saved")

    start_at = resolution.start_at
    performance = db.scalar(
        select(Performance).where(
            Performance.kopis_id == detail.kopis_id,
            Performance.scheduled_start_at == start_at,
        )
    )
    if performance is None:
        performance = db.scalar(
            select(Performance).where(
                Performance.venue_id == venue.id,
                Performance.concert_name == detail.concert_name,
                Performance.scheduled_start_at == start_at,
            )
        )

    created = performance is None
    if performance is None:
        performance = Performance(
            venue_id=venue.id,
            artist_name=resolution.ai_input["artist"],
            scheduled_start_at=start_at,
        )
        db.add(performance)

    performance.venue_id = venue.id
    performance.concert_name = detail.concert_name
    performance.performance_type = _performance_type(detail.genre)
    performance.performance_date = start_at.date()
    performance.official_runtime_min = parse_kopis_runtime_minutes(detail.runtime)
    performance.show_sequence = resolution.day_session_sequence
    performance.kopis_id = detail.kopis_id
    performance.status = _performance_status(detail.status)
    performance.last_synced_at = fetched_at
    db.flush()

    ai_input = db.get(PerformanceAIInput, performance.id)
    if ai_input is None:
        ai_input = PerformanceAIInput(performance_id=performance.id)
        db.add(ai_input)
    for field, value in resolution.ai_input.items():
        setattr(ai_input, field, value)
    ai_input.kopis_synced_at = fetched_at
    _sync_other_sessions(db, performance.id, detail.kopis_id, resolution, fetched_at)

    _upsert_source_record(
        db,
        resource_type="performance",
        external_id=detail.kopis_id,
        raw_xml=detail.raw_xml,
        fetched_at=fetched_at,
    )
    if venue_detail is not None:
        _upsert_source_record(
            db,
            resource_type="venue",
            external_id=venue_detail.kopis_venue_id,
            raw_xml=venue_detail.raw_xml,
            fetched_at=fetched_at,
        )

    db.commit()
    return _resolve_response(db, performance.id, ai_input), created


def _sync_other_sessions(
    db: Session,
    performance_id: int,
    kopis_id: str,
    resolution: Resolution,
    fetched_at: datetime,
) -> None:
    rows = db.execute(
        select(Performance.scheduled_start_at, PerformanceAIInput)
        .join(PerformanceAIInput, PerformanceAIInput.performance_id == Performance.id)
        .where(Performance.kopis_id == kopis_id, Performance.id != performance_id)
    ).all()
    for start_at, ai_input in rows:
        start_at = start_at.astimezone(SEOUL)
        if start_at not in resolution.sessions:
            db.delete(ai_input)
            continue
        locate = locate_session(list(resolution.sessions), start_at)
        for field, value in resolution.ai_input.items():
            setattr(ai_input, field, value)
        ai_input.tour_show_sequence = locate.tour_show_sequence
        ai_input.tour_show_total = locate.tour_show_total
        ai_input.is_final_show = locate.is_final_show
        ai_input.kopis_synced_at = fetched_at


def _resolve_response(
    db: Session, performance_id: int, ai_input: PerformanceAIInput
) -> PerformanceResolveResponse:
    performance = get_performance(db, performance_id)
    if performance is None:
        raise RuntimeError("resolved performance could not be loaded")
    return PerformanceResolveResponse(
        **performance.model_dump(),
        ai_input=ai_input_response(ai_input),
    )
