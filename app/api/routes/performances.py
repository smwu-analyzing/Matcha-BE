import asyncio
from datetime import date, datetime, timedelta
from functools import lru_cache
from secrets import compare_digest
from typing import Annotated, Literal
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.clients.kakao_mobility import KakaoMobilityClient
from app.clients.kopis import KopisClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.db.session import get_db, get_session_factory
from app.schemas.catalog import (
    PerformanceDetailResponse,
    PerformanceListResponse,
    PerformanceResolveResponse,
    PerformanceResponse,
)
from app.schemas.error import ErrorResponse
from app.schemas.routes import PerformanceRouteResponse
from app.schemas.kopis import (
    KopisPerformanceDateSessionsResponse,
    KopisPerformanceImportRequest,
    KopisPerformanceSearchResponse,
    KopisPerformanceSessionResponse,
    KopisUpcomingPerformanceDetailResponse,
    KopisUpcomingPerformanceResponse,
    PerformanceResolveRequest,
)
from app.services.ai_inputs import AIInputError
from app.services.catalog import get_performance, list_performances
from app.services.end_time_prediction import predict_resolved_end_time
from app.services.performance_resolve import (
    build_resolution,
    find_fresh_resolution,
    get_ai_input,
    persist_resolution,
    to_api_error,
    venue_exists,
)
from app.services.kopis_import import import_kopis_performance_with_session
from app.services.kopis_schedule import (
    parse_kopis_artist_names,
    parse_kopis_runtime_minutes,
    parse_kopis_schedule,
)


router = APIRouter()
SEOUL = ZoneInfo("Asia/Seoul")
_resolve_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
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


def get_kakao_mobility_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> KakaoMobilityClient:
    return KakaoMobilityClient(
        api_key=settings.kakao_rest_api_key,
        base_url=settings.kakao_mobility_api_base_url,
        timeout_seconds=settings.kakao_mobility_timeout_seconds,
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
        artist_names=parse_kopis_artist_names(
            detail.cast,
            concert_name=detail.concert_name,
        ),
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


@router.post(
    "/resolve",
    response_model=PerformanceResolveResponse,
    responses={
        status.HTTP_200_OK: {
            "model": PerformanceResolveResponse,
            "description": "이미 등록된 회차를 반환함",
        },
        status.HTTP_201_CREATED: {
            "model": PerformanceResolveResponse,
            "description": "선택한 회차를 새로 등록함",
        },
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "KOPIS 공연 또는 공연장을 찾을 수 없음",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "미지원 아티스트, 아티스트 식별 실패, 선택할 수 없는 회차 또는 입력값 오류",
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
    summary="선택한 공연 회차를 내부 회차로 확정",
    description=(
        "사용자가 고른 KOPIS 공연 회차를 내부 공연 회차로 등록하고 AI 입력값을 저장합니다. "
        "학습한 5개 아티스트의 공연만 등록할 수 있으며, 같은 회차는 기존 회차를 반환합니다."
    ),
    response_description="확정된 내부 공연 회차와 서버가 계산한 AI 입력값",
)
async def resolve_performance(
    payload: PerformanceResolveRequest,
    response: Response,
    client: Annotated[KopisClient, Depends(get_kopis_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[
        sessionmaker[Session],
        Depends(get_session_factory),
    ],
) -> PerformanceResolveResponse:
    async def find_cached() -> PerformanceResolveResponse | None:
        return await run_in_threadpool(
            find_fresh_resolution,
            session_factory,
            kopis_id=payload.kopis_id,
            scheduled_start_at=payload.scheduled_start_at,
            max_age_seconds=settings.kopis_detail_cache_ttl_seconds,
        )

    cached = await find_cached()
    if cached is None:
        lock = _resolve_locks.get(payload.kopis_id)
        if lock is None:
            lock = _resolve_locks[payload.kopis_id] = asyncio.Lock()
        async with lock:
            cached = await find_cached()
            if cached is None:
                resolved, created = await _resolve_from_kopis(
                    payload, client=client, session_factory=session_factory
                )
                response.status_code = (
                    status.HTTP_201_CREATED if created else status.HTTP_200_OK
                )
                return resolved

    response.status_code = status.HTTP_200_OK
    return cached


async def _resolve_from_kopis(
    payload: PerformanceResolveRequest,
    *,
    client: KopisClient,
    session_factory: sessionmaker[Session],
) -> tuple[PerformanceResolveResponse, bool]:
    detail = await client.get_performance(payload.kopis_id, use_cache=False)
    try:
        resolution = build_resolution(detail, payload.scheduled_start_at)
    except AIInputError as exc:
        raise to_api_error(exc, kopis_id=payload.kopis_id) from exc

    venue_detail = None
    if not await run_in_threadpool(venue_exists, session_factory, detail.venue_id):
        venue_detail = await client.get_venue(detail.venue_id)

    return await run_in_threadpool(
        persist_resolution,
        session_factory,
        detail=detail,
        venue_detail=venue_detail,
        resolution=resolution,
    )


def get_end_time_model(request: Request):
    """Return the model loaded once during application startup."""
    model = getattr(request.app.state, "end_time_model", None)
    if model is None:
        raise APIError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="END_TIME_MODEL_NOT_LOADED",
            message="공연 종료 시각 예측 모델을 사용할 수 없습니다.",
            details={},
        )
    return model


@router.get(
    "/{performance_id}",
    response_model=PerformanceDetailResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "해당 내부 공연 회차를 찾을 수 없음",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "AI 종료 시각을 예측할 수 없음",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "AI 모델을 사용할 수 없음",
        },
    },
    summary="공연 회차 상세 조회",
    description=(
        "내부 식별자로 등록된 공연 회차와 공연장 요약 정보를 조회합니다. "
        "AI 입력값이 저장된 회차는 종료, 퇴장 예상 시각을 함께 반환합니다."
    ),
    response_description="공연 회차, 공연장 요약과 AI 종료 예상 시각",
)
def read_performance(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    request: Request,
    db: Session = Depends(get_db),
    tour_name: Annotated[str | None, Query(min_length=1, max_length=255, description="AI 예측에 필요한 투어명")] = None,
    concert_type: Annotated[Literal["concert", "fancon", "fanmeeting"] | None, Query(description="공연 유형")] = None,
    is_final_show: Annotated[bool | None, Query(description="해당 투어의 마지막 공연 여부")] = None,
) -> PerformanceDetailResponse:
    performance = get_performance(db, performance_id)
    if performance is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연 회차를 찾을 수 없습니다.",
            details={"resource": "performance", "id": performance_id},
        )

    result = performance.model_dump(mode="json")
    ai_input = get_ai_input(db, performance_id)
    result["ai_input"] = None if ai_input is None else ai_input.model_dump(mode="json")
    result["exit_estimate"] = _estimate_exit(
        db,
        request,
        performance_id,
        {"tour_name": tour_name, "concert_type": concert_type, "is_final_show": is_final_show},
        required=False,
    )
    return PerformanceDetailResponse.model_validate(result)


def _estimate_exit(
    db: Session,
    request: Request,
    performance_id: int,
    query: dict,
    *,
    required: bool,
) -> dict | None:
    ai_input = get_ai_input(db, performance_id)
    provided = {key: value for key, value in query.items() if value is not None}
    if ai_input is None:
        if not provided and not required:
            return None
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="AI_INPUT_NOT_RESOLVED",
            message="AI 입력값이 없는 회차입니다. 먼저 POST /performances/resolve로 회차를 확정해 주세요.",
            details={"performance_id": performance_id},
        )
    conflicts = {
        key: {"query": value, "resolved": getattr(ai_input, key)}
        for key, value in provided.items()
        if value != getattr(ai_input, key)
    }
    if conflicts:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="AI_INPUT_CONFLICT",
            message="전달한 값이 서버에 저장된 AI 입력값과 다릅니다.",
            details={"performance_id": performance_id, "conflicts": conflicts},
        )
    return _predict_or_raise(
        lambda: predict_resolved_end_time(
            db,
            performance_id=performance_id,
            model=get_end_time_model(request),
        )
    )


def _predict_or_raise(predict) -> dict | None:
    try:
        return predict()
    except (ValueError, RuntimeError) as exc:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="END_TIME_PREDICTION_FAILED",
            message="공연 종료 시각을 예측할 수 없습니다.",
            details={"reason": str(exc)},
        ) from exc


@router.get(
    "/{performance_id}/route",
    response_model=PerformanceRouteResponse,
    summary="AI 퇴장 예상 시각 기반 귀가 경로 조회",
    description=(
        "공연의 P90 종료 예상 시각과 공연장 기본 퇴장 소요 시간을 더한 "
        "estimated_exit_at을 출발 시각으로 사용해 카카오모빌리티 미래 자동차 경로를 조회합니다."
    ),
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "공연 회차 없음"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse, "description": "AI 예측 또는 경로 없음"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse, "description": "AI 모델 또는 카카오 API 미설정"},
        status.HTTP_502_BAD_GATEWAY: {"model": ErrorResponse, "description": "경로 제공자 오류"},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse, "description": "경로 제공자 시간 초과"},
    },
)
async def read_performance_route(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    request: Request,
    destination_latitude: Annotated[float, Query(ge=-90, le=90)],
    destination_longitude: Annotated[float, Query(ge=-180, le=180)],
    tour_name: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    concert_type: Annotated[Literal["concert", "fancon", "fanmeeting"] | None, Query()] = None,
    is_final_show: Annotated[bool | None, Query()] = None,
    destination_name: Annotated[str, Query(min_length=1, max_length=100)] = "목적지",
    db: Session = Depends(get_db),
    route_client: KakaoMobilityClient = Depends(get_kakao_mobility_client),
) -> PerformanceRouteResponse:
    normalized_destination_name = destination_name.strip()
    if not normalized_destination_name:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DESTINATION_NAME",
            message="목적지 이름은 공백일 수 없습니다.",
            details={"field": "destination_name"},
        )

    performance = get_performance(db, performance_id)
    if performance is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연 회차를 찾을 수 없습니다.",
            details={"resource": "performance", "id": performance_id},
        )

    exit_estimate = _estimate_exit(
        db,
        request,
        performance_id,
        {"tour_name": tour_name, "concert_type": concert_type, "is_final_show": is_final_show},
        required=True,
    )

    if not exit_estimate or not exit_estimate.get("estimated_exit_at"):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EXIT_TIME_NOT_AVAILABLE",
            message="공연장의 기본 퇴장 소요 시간이 등록되어 있지 않아 출발 시각을 계산할 수 없습니다.",
            details={"performance_id": performance_id},
        )

    departure_at = datetime.fromisoformat(exit_estimate["estimated_exit_at"])
    if departure_at.tzinfo is None:
        departure_at = departure_at.replace(tzinfo=SEOUL)
    if departure_at <= datetime.now(SEOUL):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EXIT_TIME_ALREADY_PASSED",
            message="AI가 계산한 퇴장 예상 시각이 현재보다 이전이라 미래 경로를 조회할 수 없습니다.",
            details={"estimated_exit_at": departure_at.isoformat()},
        )

    route = await route_client.get_future_route(
        origin_latitude=performance.venue.location.latitude,
        origin_longitude=performance.venue.location.longitude,
        origin_name=performance.venue.name,
        destination_latitude=destination_latitude,
        destination_longitude=destination_longitude,
        destination_name=normalized_destination_name,
        departure_at=departure_at,
    )
    return PerformanceRouteResponse(
        performance_id=performance_id,
        exit_estimate=exit_estimate,
        route=route,
    )
