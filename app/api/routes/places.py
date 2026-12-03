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
        status.HTTP_429_TOO_MANY_REQUESTS: {"model": ErrorResponse},
        status.HTTP_502_BAD_GATEWAY: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
    summary="목적지 장소 검색",
)
async def search_places(
    query: Annotated[str, Query(min_length=1, max_length=100)],
    client: Annotated[KakaoPlaceClient, Depends(get_kakao_place_client)],
    page: Annotated[int, Query(ge=1, le=45)] = 1,
    size: Annotated[int, Query(ge=1, le=15)] = 15,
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
