from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, status

from app.clients.kopis import KopisClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse
from app.schemas.kopis import (
    KopisPerformanceDateSessionsResponse,
    KopisPerformanceSearchResponse,
    KopisPerformanceSessionResponse,
    KopisUpcomingPerformanceDetailResponse,
    KopisUpcomingPerformanceResponse,
)
from app.services.kopis_schedule import (
    parse_kopis_artist_names,
    parse_kopis_runtime_minutes,
    parse_kopis_schedule,
)

router = APIRouter()
SEOUL = ZoneInfo("Asia/Seoul")
KOPIS_PERFORMANCE_STATES = {
    "upcoming": ("01", "공연예정"),
    "ongoing": ("02", "공연중"),
}


@lru_cache
def _cached_kopis_client(
    api_key: str,
    base_url: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
    cache_max_entries: int,
    upcoming_cache_ttl_seconds: float,
    detail_concurrency: int,
) -> KopisClient:
    return KopisClient(
        api_key=api_key,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        detail_cache_ttl_seconds=cache_ttl_seconds,
        detail_cache_max_entries=cache_max_entries,
        upcoming_cache_ttl_seconds=upcoming_cache_ttl_seconds,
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
        settings.kopis_upcoming_cache_ttl_seconds,
        settings.kopis_artist_detail_concurrency,
    )


def get_service_date() -> date:
    return datetime.now(SEOUL).date()


@router.get(
    "/upcoming",
    response_model=KopisUpcomingPerformanceResponse,
    responses={
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "KOPIS 오류 또는 해석할 수 없는 응답",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "KOPIS API 키 미설정 또는 서비스 연결 실패",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "KOPIS 응답 시간 초과",
        },
    },
    summary="다가오는 공연 조회",
    description=(
        "검색어 없이 KOPIS에서 호출일(Asia/Seoul)부터 30일 이내의 "
        "공연예정 대중음악 공연을 조회합니다. 결과는 내부 데이터베이스에 "
        "저장되지 않으며 시작일이 가까운 순서로 반환됩니다."
    ),
    response_description="홈 화면에 노출할 다가오는 공연과 조회 기준",
)
async def read_upcoming_performances(
    client: Annotated[KopisClient, Depends(get_kopis_client)],
    service_date: Annotated[date, Depends(get_service_date)],
    limit: Annotated[
        int,
        Query(ge=3, le=5, description="반환할 다가오는 공연 수(3~5)"),
    ] = 3,
) -> KopisUpcomingPerformanceResponse:
    return await client.get_upcoming_performances(
        date_from=service_date,
        date_to=service_date + timedelta(days=29),
        limit=limit,
    )


@router.get(
    "/kopis/{kopis_id}",
    response_model=KopisUpcomingPerformanceDetailResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "KOPIS에서 공연을 찾을 수 없음",
        },
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "KOPIS 오류 또는 해석할 수 없는 응답",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "KOPIS API 키 미설정 또는 서비스 연결 실패",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "KOPIS 응답 시간 초과",
        },
    },
    summary="KOPIS 공연 날짜·회차 상세 조회",
    description=(
        "다가오는 공연 또는 검색 결과의 KOPIS ID로 상세 정보와 "
        "선택 가능한 날짜·회차 시작 시각을 조회합니다."
    ),
    response_description="공연 상세와 날짜별 선택 가능한 회차",
)
async def read_upcoming_performance_detail(
    kopis_id: Annotated[
        str,
        Path(min_length=1, max_length=50, description="KOPIS 공연 식별자"),
    ],
    client: Annotated[KopisClient, Depends(get_kopis_client)],
) -> KopisUpcomingPerformanceDetailResponse:
    detail = await client.get_performance(kopis_id)
    schedule = parse_kopis_schedule(
        start_date=detail.start_date,
        end_date=detail.end_date,
        schedule=detail.schedule,
    )
    available_dates = [
        KopisPerformanceDateSessionsResponse(
            performance_date=performance_date,
            sessions=(
                [
                    KopisPerformanceSessionResponse(
                        sequence=sequence,
                        scheduled_start_at=start_at,
                    )
                    for sequence, start_at in enumerate(start_times, start=1)
                ]
                if start_times
                else [
                    KopisPerformanceSessionResponse(
                        sequence=1,
                        scheduled_start_at=None,
                    )
                ]
            ),
        )
        for performance_date, start_times in schedule.items()
    ]
    return KopisUpcomingPerformanceDetailResponse(
        kopis_id=detail.kopis_id,
        concert_name=detail.concert_name,
        start_date=detail.start_date,
        end_date=detail.end_date,
        venue_name=detail.venue_name,
        genre=detail.genre,
        status=detail.status,
        poster_url=detail.poster_url,
        artist_names=parse_kopis_artist_names(detail.cast),
        runtime_min=parse_kopis_runtime_minutes(detail.runtime),
        schedule_text=detail.schedule,
        available_dates=available_dates,
    )


@router.get(
    "/search",
    response_model=KopisPerformanceSearchResponse,
    responses={
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "KOPIS 오류 또는 해석할 수 없는 응답",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "KOPIS API 키 미설정 또는 서비스 연결 실패",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "KOPIS 응답 시간 초과",
        },
    },
    summary="KOPIS 공연 검색",
    description=(
        "KOPIS에서 호출일(Asia/Seoul)부터 30일 이내의 공연예정 또는 "
        "공연중 공연을 검색합니다. 결과는 내부 데이터베이스에 저장되지 "
        "않습니다. `search_by=artist`는 "
        "대중음악 공연의 상세 출연진까지 확인하므로 일부 결과만 반환될 수 있습니다."
    ),
    response_description="정규화된 KOPIS 공연 검색 결과와 검색 메타데이터",
)
async def search_kopis_performances(
    query: Annotated[
        str,
        Query(
            min_length=1,
            max_length=100,
            description="공연명 또는 아티스트 검색어",
        ),
    ],
    client: Annotated[KopisClient, Depends(get_kopis_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    service_date: Annotated[date, Depends(get_service_date)],
    search_by: Annotated[
        Literal["performance", "artist"],
        Query(description="검색 기준: 공연명(performance) 또는 아티스트(artist)"),
    ] = "performance",
    performance_status: Annotated[
        Literal["upcoming", "ongoing"],
        Query(
            alias="status",
            description="KOPIS 공연 상태: 예정(upcoming) 또는 공연중(ongoing)",
        ),
    ] = "ongoing",
    page: Annotated[
        int,
        Query(ge=1, le=999, description="KOPIS 결과 페이지"),
    ] = 1,
    size: Annotated[
        int,
        Query(ge=1, le=100, description="페이지당 결과 수"),
    ] = 20,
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
    provider_status, provider_status_label = KOPIS_PERFORMANCE_STATES[
        performance_status
    ]

    if search_by == "artist":
        return await client.search_performances_by_artist(
            query=normalized_query,
            date_from=date_from,
            date_to=date_to,
            page=page,
            size=size,
            candidate_limit=settings.kopis_artist_search_candidate_limit,
            artist_aliases=settings.kopis_artist_aliases,
            performance_status=performance_status,
            provider_status=provider_status,
            provider_status_label=provider_status_label,
        )
    return await client.search_performances(
        query=normalized_query,
        date_from=date_from,
        date_to=date_to,
        page=page,
        size=size,
        performance_status=performance_status,
        provider_status=provider_status,
    )

