from datetime import date, datetime, timedelta
from functools import lru_cache
from secrets import compare_digest
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Path, Query, Response, status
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


def require_kopis_import_authorization(
    settings: Annotated[Settings, Depends(get_settings)],
    provided_key: Annotated[
        str | None,
        Header(
            alias="X-KOPIS-Import-Key",
            description=(
                "KOPIS 공연 회차를 가져올 수 있는 운영자 키. "
                "누락하거나 올바르지 않으면 401을 반환합니다."
            ),
        ),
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


@router.get(
    "",
    response_model=PerformanceListResponse,
    summary="등록된 공연 회차 목록 조회",
    description=(
        "내부 데이터베이스에 등록된 공연 회차를 조회합니다. "
        "아티스트명, 공연일 범위와 내부 상태로 결과를 필터링할 수 있습니다."
    ),
    response_description="공연일과 시작 시각 순으로 정렬된 공연 회차 목록",
)
def read_performances(
    artist_name: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=100,
            description="아티스트명 부분 일치 검색",
        ),
    ] = None,
    date_from: Annotated[
        date | None,
        Query(description="조회할 공연일의 시작일(포함)"),
    ] = None,
    date_to: Annotated[
        date | None,
        Query(description="조회할 공연일의 종료일(포함)"),
    ] = None,
    performance_status: Annotated[
        str | None,
        Query(
            alias="status",
            min_length=1,
            max_length=20,
            description="내부 공연 상태의 정확한 값(예: scheduled, cancelled)",
        ),
    ] = None,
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
        "KOPIS에서 호출일(Asia/Seoul)부터 30일 이내의 공연중 공연을 검색합니다. "
        "결과는 내부 데이터베이스에 저장되지 않습니다. `search_by=artist`는 "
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
        status.HTTP_200_OK: {
            "model": PerformanceResponse,
            "description": "이미 등록된 회차를 최신 KOPIS 정보로 갱신함",
        },
        status.HTTP_201_CREATED: {
            "model": PerformanceResponse,
            "description": "새 공연 회차를 등록함",
        },
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "운영자 키가 누락되었거나 올바르지 않음",
        },
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "KOPIS 공연 또는 공연장을 찾을 수 없음",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "공연 기간 밖의 회차이거나 입력값이 올바르지 않음",
        },
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "KOPIS 오류 또는 해석할 수 없는 응답",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "KOPIS 또는 운영자 인증 설정을 사용할 수 없음",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "KOPIS 응답 시간 초과",
        },
    },
    summary="선택한 KOPIS 공연 회차 가져오기",
    description=(
        "운영자가 KOPIS 검색 결과에서 선택한 공연의 상세 정보와 공연장 정보를 "
        "조회해 내부 공연 회차로 저장합니다. `kopis_id`와 회차 시작 시각이 같으면 "
        "새로 만들지 않고 기존 데이터를 갱신합니다."
    ),
    response_description="등록하거나 갱신한 내부 공연 회차",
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
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "해당 내부 공연 회차를 찾을 수 없음",
        }
    },
    summary="공연 회차 상세 조회",
    description="내부 식별자로 등록된 공연 회차와 공연장 요약 정보를 조회합니다.",
    response_description="공연 회차와 공연장 요약 정보",
)
def read_performance(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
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
