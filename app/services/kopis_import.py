import hashlib
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import status
from geoalchemy2.elements import WKTElement
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.clients.kopis import KopisPerformanceDetail, KopisVenueDetail
from app.core.exceptions import APIError
from app.models import DataSourceRecord, Performance, Venue
from app.schemas.catalog import PerformanceResponse
from app.schemas.kopis import KopisPerformanceImportRequest
from app.services.catalog import get_performance

SEOUL = ZoneInfo("Asia/Seoul")

_STATUS_MAP = {
    "공연예정": "scheduled",
    "공연중": "ongoing",
    "공연완료": "completed",
    "공연취소": "cancelled",
}

_GENRE_MAP = {
    "대중음악": "concert",
    "뮤지컬": "musical",
    "연극": "play",
    "무용(서양/한국무용)": "dance",
    "대중무용": "dance",
    "서양음악(클래식)": "classical",
    "한국음악(국악)": "traditional_music",
    "서커스/마술": "circus_magic",
    "복합": "mixed",
}


def import_kopis_performance(
    db: Session,
    *,
    request: KopisPerformanceImportRequest,
    performance_detail: KopisPerformanceDetail,
    venue_detail: KopisVenueDetail,
) -> tuple[PerformanceResponse, bool]:
    try:
        return _persist_kopis_performance(
            db,
            request=request,
            performance_detail=performance_detail,
            venue_detail=venue_detail,
        )
    except IntegrityError:
        # A concurrent import can create the same venue or session after our
        # initial lookup. Retry once so the second request updates that row.
        db.rollback()
        return _persist_kopis_performance(
            db,
            request=request,
            performance_detail=performance_detail,
            venue_detail=venue_detail,
        )


def import_kopis_performance_with_session(
    session_factory: sessionmaker[Session],
    *,
    request: KopisPerformanceImportRequest,
    performance_detail: KopisPerformanceDetail,
    venue_detail: KopisVenueDetail,
) -> tuple[PerformanceResponse, bool]:
    with session_factory() as db:
        return import_kopis_performance(
            db,
            request=request,
            performance_detail=performance_detail,
            venue_detail=venue_detail,
        )


def _persist_kopis_performance(
    db: Session,
    *,
    request: KopisPerformanceImportRequest,
    performance_detail: KopisPerformanceDetail,
    venue_detail: KopisVenueDetail,
) -> tuple[PerformanceResponse, bool]:
    scheduled_start_at = request.scheduled_start_at.astimezone(SEOUL)
    performance_date = scheduled_start_at.date()
    if not performance_detail.start_date <= performance_date <= performance_detail.end_date:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_PERFORMANCE_SESSION",
            message="선택한 회차가 KOPIS 공연 기간에 포함되지 않습니다.",
            details={
                "kopis_id": performance_detail.kopis_id,
                "scheduled_start_at": scheduled_start_at.isoformat(),
                "performance_start_date": performance_detail.start_date.isoformat(),
                "performance_end_date": performance_detail.end_date.isoformat(),
            },
        )

    fetched_at = datetime.now(timezone.utc)
    venue = _upsert_venue(db, detail=venue_detail)
    db.flush()

    performance = db.scalar(
        select(Performance).where(
            Performance.kopis_id == performance_detail.kopis_id,
            Performance.scheduled_start_at == scheduled_start_at,
        )
    )
    if performance is None:
        performance = db.scalar(
            select(Performance).where(
                Performance.venue_id == venue.id,
                Performance.concert_name == performance_detail.concert_name,
                Performance.scheduled_start_at == scheduled_start_at,
            )
        )

    created = performance is None
    if performance is None:
        performance = Performance(
            venue_id=venue.id,
            artist_name=request.artist_name,
            concert_name=performance_detail.concert_name,
            performance_type=_performance_type(performance_detail.genre),
            performance_date=performance_date,
            scheduled_start_at=scheduled_start_at,
            official_runtime_min=_runtime_minutes(performance_detail.runtime),
            show_sequence=request.show_sequence,
            kopis_id=performance_detail.kopis_id,
            status=_performance_status(performance_detail.status),
            last_synced_at=fetched_at,
        )
        db.add(performance)
    else:
        performance.venue_id = venue.id
        performance.artist_name = request.artist_name
        performance.concert_name = performance_detail.concert_name
        performance.performance_type = _performance_type(performance_detail.genre)
        performance.performance_date = performance_date
        performance.scheduled_start_at = scheduled_start_at
        performance.official_runtime_min = _runtime_minutes(performance_detail.runtime)
        performance.show_sequence = request.show_sequence
        performance.kopis_id = performance_detail.kopis_id
        performance.status = _performance_status(performance_detail.status)
        performance.last_synced_at = fetched_at

    _upsert_source_record(
        db,
        resource_type="performance",
        external_id=performance_detail.kopis_id,
        raw_xml=performance_detail.raw_xml,
        fetched_at=fetched_at,
    )
    _upsert_source_record(
        db,
        resource_type="venue",
        external_id=venue_detail.kopis_venue_id,
        raw_xml=venue_detail.raw_xml,
        fetched_at=fetched_at,
    )

    db.commit()
    response = get_performance(db, performance.id)
    if response is None:  # pragma: no cover - committed row must be queryable
        raise RuntimeError("imported performance could not be loaded")
    return response, created


def _upsert_venue(db: Session, *, detail: KopisVenueDetail) -> Venue:
    venue = db.scalar(
        select(Venue).where(Venue.kopis_venue_id == detail.kopis_venue_id)
    )
    location = WKTElement(
        f"POINT({detail.longitude} {detail.latitude})",
        srid=4326,
    )
    if venue is None:
        venue = Venue(
            name=detail.name,
            address=detail.address,
            location=location,
            kopis_venue_id=detail.kopis_venue_id,
        )
        db.add(venue)
        return venue

    venue.name = detail.name
    venue.address = detail.address
    venue.location = location
    return venue


def _upsert_source_record(
    db: Session,
    *,
    resource_type: str,
    external_id: str,
    raw_xml: str,
    fetched_at: datetime,
) -> None:
    record = db.scalar(
        select(DataSourceRecord).where(
            DataSourceRecord.source == "kopis",
            DataSourceRecord.resource_type == resource_type,
            DataSourceRecord.external_id == external_id,
        )
    )
    payload_hash = hashlib.sha256(raw_xml.encode("utf-8")).hexdigest()
    raw_payload = {"xml": raw_xml}
    if record is None:
        db.add(
            DataSourceRecord(
                source="kopis",
                resource_type=resource_type,
                external_id=external_id,
                payload_hash=payload_hash,
                raw_payload=raw_payload,
                fetched_at=fetched_at,
            )
        )
        return

    record.payload_hash = payload_hash
    record.raw_payload = raw_payload
    record.fetched_at = fetched_at


def _runtime_minutes(runtime: str | None) -> int | None:
    if runtime is None:
        return None
    hours_match = re.search(r"(\d+)\s*시간", runtime)
    minutes_match = re.search(r"(\d+)\s*분", runtime)
    if hours_match is None and minutes_match is None:
        return None
    hours = int(hours_match.group(1)) if hours_match else 0
    minutes = int(minutes_match.group(1)) if minutes_match else 0
    total = hours * 60 + minutes
    return total or None


def _performance_status(kopis_status: str) -> str:
    return _STATUS_MAP.get(kopis_status, "unknown")


def _performance_type(genre: str) -> str:
    return _GENRE_MAP.get(genre, "other")
