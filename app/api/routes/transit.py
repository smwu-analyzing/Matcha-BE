from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.clients.kakao_transit import KakaoTransitClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse
from app.schemas.transit import PublicTransitRoutesResponse

router = APIRouter()


def get_kakao_transit_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> KakaoTransitClient:
    return KakaoTransitClient(
        api_key=settings.kakao_rest_api_key,
        base_url=settings.kakao_transit_api_base_url,
        timeout_seconds=settings.kakao_transit_timeout_seconds,
    )


@router.get(
    "/public-transit",
    response_model=PublicTransitRoutesResponse,
    summary="대중교통 경로 추천",
    description=(
        "출발지와 목적지의 WGS84 좌표로 카카오맵 대중교통 경로 후보를 조회합니다. "
        "응답은 현재 경로 후보이며 출발 시각 기반 막차 가능 여부를 보장하지 않습니다."
    ),
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "잘못된 좌표·명칭 또는 경로 없음",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": "카카오 API 쿼터 초과",
        },
        status.HTTP_502_BAD_GATEWAY: {
            "model": ErrorResponse,
            "description": "카카오 API 오류 또는 해석할 수 없는 응답",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ErrorResponse,
            "description": "카카오 REST API 키 미설정",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "카카오 API 응답 시간 초과",
        },
    },
)
async def read_public_transit_routes(
    origin_latitude: Annotated[
        float,
        Query(ge=-90, le=90, description="출발지 위도(WGS84)"),
    ],
    origin_longitude: Annotated[
        float,
        Query(ge=-180, le=180, description="출발지 경도(WGS84)"),
    ],
    destination_latitude: Annotated[
        float,
        Query(ge=-90, le=90, description="목적지 위도(WGS84)"),
    ],
    destination_longitude: Annotated[
        float,
        Query(ge=-180, le=180, description="목적지 경도(WGS84)"),
    ],
    client: Annotated[KakaoTransitClient, Depends(get_kakao_transit_client)],
    origin_name: Annotated[
        str,
        Query(min_length=1, max_length=100, description="출발지 표시명"),
    ] = "출발",
    destination_name: Annotated[
        str,
        Query(min_length=1, max_length=100, description="목적지 표시명"),
    ] = "도착",
) -> PublicTransitRoutesResponse:
    normalized_origin_name = origin_name.strip()
    normalized_destination_name = destination_name.strip()
    if not normalized_origin_name:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_ORIGIN_NAME",
            message="출발지 이름은 공백일 수 없습니다.",
            details={"field": "origin_name"},
        )
    if not normalized_destination_name:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DESTINATION_NAME",
            message="목적지 이름은 공백일 수 없습니다.",
            details={"field": "destination_name"},
        )
    if (
        origin_latitude == destination_latitude
        and origin_longitude == destination_longitude
    ):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="TRANSIT_ROUTE_INVALID_REQUEST",
            message="출발지와 목적지는 서로 달라야 합니다.",
            details={"reason": "equal_points"},
        )

    return await client.get_routes(
        origin_latitude=origin_latitude,
        origin_longitude=origin_longitude,
        origin_name=normalized_origin_name,
        destination_latitude=destination_latitude,
        destination_longitude=destination_longitude,
        destination_name=normalized_destination_name,
    )
