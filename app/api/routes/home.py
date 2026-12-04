from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.routes.performances import get_kopis_client, get_service_date
from app.clients.kopis import KopisClient
from app.schemas.error import ErrorResponse
from app.schemas.kopis import KopisUpcomingPerformanceResponse

router = APIRouter()


@router.get(
    "/upcoming-performances",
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
    summary="홈 다가오는 공연 조회",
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
        Query(
            ge=3,
            le=5,
            description="홈 화면에 반환할 공연 수(3~5)",
        ),
    ] = 3,
) -> KopisUpcomingPerformanceResponse:
    return await client.get_upcoming_performances(
        date_from=service_date,
        date_to=service_date + timedelta(days=29),
        limit=limit,
    )
