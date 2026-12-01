from datetime import date

from geoalchemy2 import Geometry
from sqlalchemy import Float, Select, cast, func, select
from sqlalchemy.orm import Session

from app.models import Performance, Venue
from app.schemas.catalog import (
    PerformanceListResponse,
    PerformanceResponse,
    PointResponse,
    VenueDetailResponse,
    VenueSummaryResponse,
)


def _coordinates() -> tuple[object, object]:
    geometry = cast(
        Venue.location,
        Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
    )
    latitude = func.ST_Y(geometry, type_=Float).label("latitude")
    longitude = func.ST_X(geometry, type_=Float).label("longitude")
    return latitude, longitude


def _performance_statement() -> Select[tuple[Performance, Venue, float, float]]:
    latitude, longitude = _coordinates()
    return select(Performance, Venue, latitude, longitude).join(
        Venue, Performance.venue_id == Venue.id
    )


def _venue_summary(
    venue: Venue, latitude: float, longitude: float
) -> VenueSummaryResponse:
    return VenueSummaryResponse(
        id=venue.id,
        name=venue.name,
        address=venue.address,
        location=PointResponse(latitude=latitude, longitude=longitude),
        kopis_venue_id=venue.kopis_venue_id,
        default_exit_min=venue.default_exit_min,
    )


def _performance_response(
    performance: Performance,
    venue: Venue,
    latitude: float,
    longitude: float,
) -> PerformanceResponse:
    return PerformanceResponse(
        id=performance.id,
        artist_name=performance.artist_name,
        concert_name=performance.concert_name,
        performance_type=performance.performance_type,
        performance_date=performance.performance_date,
        scheduled_start_at=performance.scheduled_start_at,
        official_runtime_min=performance.official_runtime_min,
        show_sequence=performance.show_sequence,
        kopis_id=performance.kopis_id,
        status=performance.status,
        venue=_venue_summary(venue, latitude, longitude),
    )


def list_performances(
    db: Session,
    *,
    artist_name: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    performance_status: str | None = None,
) -> PerformanceListResponse:
    statement = _performance_statement()

    if artist_name is not None:
        statement = statement.where(
            Performance.artist_name.ilike(f"%{artist_name.strip()}%")
        )
    if date_from is not None:
        statement = statement.where(Performance.performance_date >= date_from)
    if date_to is not None:
        statement = statement.where(Performance.performance_date <= date_to)
    if performance_status is not None:
        statement = statement.where(Performance.status == performance_status)

    statement = statement.order_by(
        Performance.performance_date,
        Performance.scheduled_start_at,
        Performance.id,
    )
    rows = db.execute(statement).all()
    return PerformanceListResponse(
        items=[_performance_response(*row) for row in rows]
    )


def get_performance(
    db: Session, performance_id: int
) -> PerformanceResponse | None:
    statement = _performance_statement().where(Performance.id == performance_id)
    row = db.execute(statement).one_or_none()
    return _performance_response(*row) if row is not None else None


def get_venue(db: Session, venue_id: int) -> VenueDetailResponse | None:
    latitude, longitude = _coordinates()
    statement = select(Venue, latitude, longitude).where(Venue.id == venue_id)
    row = db.execute(statement).one_or_none()
    if row is None:
        return None

    venue, latitude_value, longitude_value = row
    summary = _venue_summary(venue, latitude_value, longitude_value)
    return VenueDetailResponse(
        **summary.model_dump(),
        created_at=venue.created_at,
        updated_at=venue.updated_at,
    )
