from datetime import date, datetime, timedelta
from functools import lru_cache
from secrets import compare_digest
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.clients.kopis import KopisClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.db.session import get_db, get_session_factory
from app.schemas.catalog import PerformanceListResponse, PerformanceResponse
from app.schemas.error import ErrorResponse
from app.schemas.kopis import (
    KopisPerformanceImportRequest,
    KopisPerformanceSearchResponse,
)
from app.services.catalog import get_performance, list_performances
from app.services.kopis_import import import_kopis_performance_with_session

router = APIRouter()
SEOUL = ZoneInfo("Asia/Seoul")


@lru_cache
def _cached_kopis_client(
    api_key: str,
    base_url: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
    cache_max_entries: int,
    detail_concurrency: int,
) -> KopisClient:
    return KopisClient(
        api_key=api_key,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        detail_cache_ttl_seconds=cache_ttl_seconds,
        detail_cache_max_entries=cache_max_entries,
        detail_concurrency=detail_concurrency,
    )


def get_kopis_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> KopisClient:
    return _cached_kopis_client(
        settings.kopis_api_key,
        settings.kopis_api_base_url,
        settings.kopis_api_timeout_seconds,
        settings.kopis_detail_cache_ttl_seconds,
        settings.kopis_detail_cache_max_entries,
        settings.kopis_artist_detail_concurrency,
    )


def get_service_date() -> date:
    return datetime.now(SEOUL).date()


def require_kopis_import_authorization(
    settings: Annotated[Settings, Depends(get_settings)],
    provided_key: Annotated[
        str | None,
        Header(alias="X-KOPIS-Import-Key"),
    ] = None,
) -> None:
    configured_key = settings.kopis_import_api_key
    if not configured_key:
        raise APIError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="KOPIS_IMPORT_AUTH_NOT_CONFIGURED",
            message="KOPIS 공연 가져오기 인증이 설정되지 않았습니다.",
            details={},
        )
    if provided_key is None or not compare_digest(provided_key, configured_key):
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="KOPIS_IMPORT_UNAUTHORIZED",
            message="KOPIS 공연 가져오기 권한이 없습니다.",
            details={},
        )


@router.get("", response_model=PerformanceListResponse, summary="공연 회차 목록 조회")
def read_performances(
    artist_name: str | None = Query(default=None, min_length=1, max_length=100),
    date_from: date | None = None,
    date_to: date | None = None,
    performance_status: str | None = Query(
        default=None, alias="status", min_length=1, max_length=20
    ),
    db: Session = Depends(get_db),
) -> PerformanceListResponse:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DATE_RANGE",
            message="date_from은 date_to보다 늦을 수 없습니다.",
            details={
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
            },
        )

    return list_performances(
        db,
        artist_name=artist_name,
        date_from=date_from,
        date_to=date_to,
        performance_status=performance_status,
    )


@router.get(
    "/search",
    response_model=KopisPerformanceSearchResponse,
    responses={
        status.HTTP_502_BAD_GATEWAY: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
    summary="KOPIS 공연 검색",
)
async def search_kopis_performances(
    query: Annotated[str, Query(min_length=1, max_length=100)],
    client: Annotated[KopisClient, Depends(get_kopis_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    service_date: Annotated[date, Depends(get_service_date)],
    search_by: Literal["performance", "artist"] = "performance",
    page: Annotated[int, Query(ge=1, le=999)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> KopisPerformanceSearchResponse:
    normalized_query = query.strip()
    if not normalized_query:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_PERFORMANCE_QUERY",
            message="검색어는 공백으로만 구성될 수 없습니다.",
            details={"field": "query"},
        )
    date_from = service_date
    date_to = service_date + timedelta(days=29)

    if search_by == "artist":
        return await client.search_performances_by_artist(
            query=normalized_query,
            date_from=date_from,
            date_to=date_to,
            page=page,
            size=size,
            candidate_limit=settings.kopis_artist_search_candidate_limit,
            artist_aliases=settings.kopis_artist_aliases,
        )
    return await client.search_performances(
        query=normalized_query,
        date_from=date_from,
        date_to=date_to,
        page=page,
        size=size,
    )


@router.post(
    "/import",
    response_model=PerformanceResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_502_BAD_GATEWAY: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
    summary="KOPIS 공연 회차 가져오기",
)
async def import_performance_from_kopis(
    payload: KopisPerformanceImportRequest,
    response: Response,
    client: Annotated[KopisClient, Depends(get_kopis_client)],
    _: Annotated[None, Depends(require_kopis_import_authorization)],
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
) -> PerformanceResponse:
    performance_detail = await client.get_performance(
        payload.kopis_id,
        use_cache=False,
    )
    venue_detail = await client.get_venue(performance_detail.venue_id)
    imported, created = await run_in_threadpool(
        import_kopis_performance_with_session,
        session_factory,
        request=payload,
        performance_detail=performance_detail,
        venue_detail=venue_detail,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return imported


@router.get(
    "/{performance_id}",
    response_model=PerformanceResponse,
    responses={status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}},
    summary="공연 회차 상세 조회",
)
def read_performance(
    performance_id: int,
    db: Session = Depends(get_db),
) -> PerformanceResponse:
    performance = get_performance(db, performance_id)
    if performance is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연 회차를 찾을 수 없습니다.",
            details={"resource": "performance", "id": performance_id},
        )
    return performance
