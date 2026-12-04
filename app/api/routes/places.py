from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.clients.kakao_places import KakaoPlaceClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse
from app.schemas.places import PlaceSearchResponse

router = APIRouter()


def get_kakao_place_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> KakaoPlaceClient:
    return KakaoPlaceClient(
        api_key=settings.kakao_rest_api_key,
        base_url=settings.kakao_local_api_base_url,
        timeout_seconds=settings.kakao_place_search_timeout_seconds,
    )


@router.get(
    "/search",
    response_model=PlaceSearchResponse,
    responses={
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
            "description": "카카오 API 키 미설정 또는 서비스 연결 실패",
        },
        status.HTTP_504_GATEWAY_TIMEOUT: {
            "model": ErrorResponse,
            "description": "카카오 API 응답 시간 초과",
        },
    },
    summary="목적지 장소 검색",
    description=(
        "카카오 로컬 키워드 검색을 호출해 귀가 목적지 후보를 찾고, "
        "주소와 위도·경도를 내부 응답 형식으로 정규화합니다. 검색 이력은 저장하지 않습니다."
    ),
    response_description="정규화된 목적지 후보와 카카오 페이지네이션 메타데이터",
)
async def search_places(
    query: Annotated[
        str,
        Query(
            min_length=1,
            max_length=100,
            description="검색할 장소명, 주소 또는 키워드",
        ),
    ],
    client: Annotated[KakaoPlaceClient, Depends(get_kakao_place_client)],
    page: Annotated[
        int,
        Query(ge=1, le=45, description="카카오 검색 결과 페이지"),
    ] = 1,
    size: Annotated[
        int,
        Query(ge=1, le=15, description="페이지당 결과 수"),
    ] = 15,
) -> PlaceSearchResponse:
    normalized_query = query.strip()
    if not normalized_query:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_PLACE_QUERY",
            message="검색어는 공백으로만 구성될 수 없습니다.",
            details={"field": "query"},
        )

    return await client.search_places(
        normalized_query,
        page=page,
        size=size,
    )
