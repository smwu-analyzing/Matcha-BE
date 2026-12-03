from typing import Any

import httpx
from fastapi import status
from pydantic import ValidationError

from app.core.exceptions import APIError
from app.schemas.places import (
    PlaceLocationResponse,
    PlaceSearchItemResponse,
    PlaceSearchMetaResponse,
    PlaceSearchResponse,
)


class KakaoPlaceClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://dapi.kakao.com",
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def search_places(
        self,
        query: str,
        *,
        page: int = 1,
        size: int = 15,
    ) -> PlaceSearchResponse:
        if not self.api_key:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="KAKAO_API_NOT_CONFIGURED",
                message="카카오 장소 검색 API가 설정되지 않았습니다.",
                details={"provider": "kakao"},
            )

        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                response = await client.get(
                    "/v2/local/search/keyword.json",
                    headers={"Authorization": f"KakaoAK {self.api_key}"},
                    params={"query": query, "page": page, "size": size},
                )
        except httpx.TimeoutException as exc:
            raise APIError(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                code="KAKAO_API_TIMEOUT",
                message="카카오 장소 검색 응답 시간이 초과되었습니다.",
                details={"provider": "kakao"},
            ) from exc
        except httpx.RequestError as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_API_UNAVAILABLE",
                message="카카오 장소 검색 서비스에 연결할 수 없습니다.",
                details={"provider": "kakao"},
            ) from exc

        if self._is_quota_exceeded(response):
            raise APIError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                code="KAKAO_API_QUOTA_EXCEEDED",
                message="카카오 장소 검색 API 사용량 한도를 초과했습니다.",
                details={
                    "provider": "kakao",
                    "upstream_status": response.status_code,
                },
            )
        if response.is_error:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_API_ERROR",
                message="카카오 장소 검색 중 외부 서비스 오류가 발생했습니다.",
                details={
                    "provider": "kakao",
                    "upstream_status": response.status_code,
                },
            )

        return self._parse_response(response, page=page, size=size)

    @staticmethod
    def _is_quota_exceeded(response: httpx.Response) -> bool:
        if response.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            return True
        if response.status_code != status.HTTP_400_BAD_REQUEST:
            return False

        try:
            payload: Any = response.json()
        except ValueError:
            return False

        return isinstance(payload, dict) and payload.get("code") == -10

    @staticmethod
    def _parse_response(
        response: httpx.Response,
        *,
        page: int,
        size: int,
    ) -> PlaceSearchResponse:
        try:
            payload: Any = response.json()
            if not isinstance(payload, dict):
                raise TypeError("response body must be an object")

            documents = payload["documents"]
            meta = payload["meta"]
            if not isinstance(documents, list) or not isinstance(meta, dict):
                raise TypeError("invalid Kakao response shape")

            items = [KakaoPlaceClient._parse_document(item) for item in documents]
            response_meta = PlaceSearchMetaResponse(
                total_count=meta["total_count"],
                pageable_count=meta["pageable_count"],
                is_end=meta["is_end"],
                page=page,
                size=size,
            )
            return PlaceSearchResponse(items=items, meta=response_meta)
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_API_INVALID_RESPONSE",
                message="카카오 장소 검색 응답을 처리할 수 없습니다.",
                details={"provider": "kakao"},
            ) from exc

    @staticmethod
    def _parse_document(document: Any) -> PlaceSearchItemResponse:
        if not isinstance(document, dict):
            raise TypeError("place document must be an object")

        return PlaceSearchItemResponse(
            id=document["id"],
            name=document["place_name"],
            category_name=document.get("category_name") or None,
            phone=document.get("phone") or None,
            address=document.get("address_name") or "",
            road_address=document.get("road_address_name") or None,
            location=PlaceLocationResponse(
                latitude=float(document["y"]),
                longitude=float(document["x"]),
            ),
            place_url=document.get("place_url") or None,
        )
