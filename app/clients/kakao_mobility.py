from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

import math

import httpx
from fastapi import status

from app.core.exceptions import APIError
from app.schemas.routes import DrivingRouteResponse, DrivingRouteSummary


class KakaoMobilityClient:
    """Kakao Mobility future-driving route client."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://apis-navi.kakaomobility.com",
        timeout_seconds: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def get_future_route(
        self,
        *,
        origin_latitude: float,
        origin_longitude: float,
        origin_name: str,
        destination_latitude: float,
        destination_longitude: float,
        destination_name: str,
        departure_at: datetime,
    ) -> DrivingRouteResponse:
        if not self.api_key:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="KAKAO_MOBILITY_NOT_CONFIGURED",
                message="카카오모빌리티 길찾기 API 키가 설정되지 않았습니다.",
                details={"provider": "kakao_mobility"},
            )

        departure_text = departure_at.strftime("%Y%m%d%H%M")
        params = {
            "origin": f"{origin_longitude},{origin_latitude},name={origin_name}",
            "destination": (
                f"{destination_longitude},{destination_latitude},name={destination_name}"
            ),
            "departure_time": departure_text,
            "priority": "RECOMMEND",
            "alternatives": "true",
            "summary": "false",
            "road_details": "false",
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                response = await client.get(
                    "/v1/future/directions",
                    headers={"Authorization": f"KakaoAK {self.api_key}"},
                    params=params,
                )
        except httpx.TimeoutException as exc:
            raise APIError(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                code="KAKAO_ROUTE_TIMEOUT",
                message="카카오모빌리티 경로 조회 시간이 초과되었습니다.",
                details={"provider": "kakao_mobility"},
            ) from exc
        except httpx.RequestError as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_ROUTE_UNAVAILABLE",
                message="카카오모빌리티 경로 서비스에 연결할 수 없습니다.",
                details={"provider": "kakao_mobility"},
            ) from exc

        if response.is_error:
            code = (
                "KAKAO_ROUTE_QUOTA_EXCEEDED"
                if response.status_code == 429
                else "KAKAO_ROUTE_API_ERROR"
            )
            raise APIError(
                status_code=(
                    status.HTTP_429_TOO_MANY_REQUESTS
                    if response.status_code == 429
                    else status.HTTP_502_BAD_GATEWAY
                ),
                code=code,
                message="카카오모빌리티 경로 조회에 실패했습니다.",
                details={
                    "provider": "kakao_mobility",
                    "upstream_status": response.status_code,
                },
            )

        try:
            payload: Any = response.json()
            if not isinstance(payload, dict):
                raise TypeError("response payload must be a mapping")

            routes = payload.get("routes")
            if not isinstance(routes, list):
                raise TypeError("routes must be a list")

            # An empty list is a valid provider response meaning no route exists.
            if not routes:
                raise APIError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="KAKAO_ROUTE_NOT_FOUND",
                    message="요청한 시간의 자동차 경로를 찾을 수 없습니다.",
                    details={"result_msg": ""},
                )

            if any(not isinstance(item, dict) for item in routes):
                raise TypeError("each route must be a mapping")

            successful = [item for item in routes if item.get("result_code") == 0]
            if not successful:
                result = routes[0]
                raise APIError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="KAKAO_ROUTE_NOT_FOUND",
                    message="요청한 시간의 자동차 경로를 찾을 수 없습니다.",
                    details={"result_msg": result.get("result_msg", "")},
                )

            # Kakao returns recommended route first; retain its route geometry.
            first = successful[0]
            summary = first.get("summary")
            if not isinstance(summary, dict):
                raise TypeError("route summary must be a mapping")

            distance = int(summary["distance"])
            duration = int(summary["duration"])
            if distance < 0 or duration < 0:
                raise ValueError("distance and duration must not be negative")

            fare = summary.get("fare", {})
            if not isinstance(fare, dict):
                raise TypeError("fare must be a mapping")

            sections = first.get("sections", [])
            if not isinstance(sections, list):
                raise TypeError("sections must be a list")

            points: list[list[float]] = []
            for section in sections:
                if not isinstance(section, dict):
                    raise TypeError("each section must be a mapping")
                roads = section.get("roads", [])
                if roads is None:
                    roads = []
                if not isinstance(roads, list):
                    raise TypeError("roads must be a list")
                for road in roads:
                    if not isinstance(road, dict):
                        raise TypeError("each road must be a mapping")
                    vertices = road.get("vertexes", [])
                    if not isinstance(vertices, list) or len(vertices) % 2:
                        raise TypeError("road vertexes must be an even-length list")
                    for index in range(0, len(vertices) - 1, 2):
                        pair = [float(vertices[index + 1]), float(vertices[index])]
                        if not all(math.isfinite(value) for value in pair):
                            raise ValueError("route coordinates must be finite")
                        if not -90 <= pair[0] <= 90 or not -180 <= pair[1] <= 180:
                            raise ValueError("route coordinates are out of range")
                        if not points or points[-1] != pair:
                            points.append(pair)

            arrival = departure_at + timedelta(seconds=duration)
            return DrivingRouteResponse(
                provider="kakao_mobility",
                departure_at=departure_at,
                arrival_estimate_at=arrival,
                origin_name=origin_name,
                destination_name=destination_name,
                origin={"latitude": origin_latitude, "longitude": origin_longitude},
                destination={
                    "latitude": destination_latitude,
                    "longitude": destination_longitude,
                },
                summary=DrivingRouteSummary(
                    distance_m=distance,
                    duration_sec=duration,
                    taxi_fare=fare.get("taxi"),
                    toll_fare=fare.get("toll"),
                ),
                route_points=points,
                navigation_url=(
                    "https://map.kakao.com/link/to/"
                    + quote(destination_name)
                    + f",{destination_latitude},{destination_longitude}"
                ),
                note=(
                    "AI P90 퇴장 예상 시각을 출발 시각으로 사용한 미래 자동차 경로입니다. "
                    "대중교통·막차 경로가 아니며 실제 퇴장 및 교통 상황에 따라 달라질 수 있습니다."
                ),
            )
        except APIError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_ROUTE_INVALID_RESPONSE",
                message="카카오모빌리티 경로 응답을 처리할 수 없습니다.",
                details={"provider": "kakao_mobility"},
            ) from exc
