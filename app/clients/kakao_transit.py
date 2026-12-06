from typing import Any

import math

import httpx
from fastapi import status
from pydantic import ValidationError

from app.core.exceptions import APIError
from app.schemas.transit import (
    PublicTransitRoutesResponse,
    TransitFareResponse,
    TransitLocationResponse,
    TransitRouteCountsResponse,
    TransitRouteResponse,
    TransitStepResponse,
    TransitStopResponse,
    TransitVehicleResponse,
)


class KakaoTransitClient:
    """Kakao Map public-transit route client."""

    _ROUTE_MODES = {
        "BUS": "bus",
        "SUBWAY": "subway",
        "BUS_AND_SUBWAY": "bus_and_subway",
    }
    _STEP_MODES = {
        "BUS": "bus",
        "SUBWAY": "subway",
        "WALKING": "walking",
    }

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://dapi.kakao.com",
        timeout_seconds: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def get_routes(
        self,
        *,
        origin_latitude: float,
        origin_longitude: float,
        origin_name: str,
        destination_latitude: float,
        destination_longitude: float,
        destination_name: str,
    ) -> PublicTransitRoutesResponse:
        if not self.api_key:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="KAKAO_TRANSIT_NOT_CONFIGURED",
                message="카카오 대중교통 경로 API가 설정되지 않았습니다.",
                details={"provider": "kakao_map"},
            )

        params = {
            "start_x": origin_longitude,
            "start_y": origin_latitude,
            "s_name": origin_name,
            "end_x": destination_longitude,
            "end_y": destination_latitude,
            "e_name": destination_name,
            "input_coord": "WGS84",
            "output_coord": "WGS84",
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                response = await client.get(
                    "/v2/routing/publictraffic",
                    headers={"Authorization": f"KakaoAK {self.api_key}"},
                    params=params,
                )
        except httpx.TimeoutException as exc:
            raise APIError(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                code="KAKAO_TRANSIT_TIMEOUT",
                message="카카오 대중교통 경로 조회 시간이 초과되었습니다.",
                details={"provider": "kakao_map"},
            ) from exc
        except httpx.RequestError as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_TRANSIT_UNAVAILABLE",
                message="카카오 대중교통 경로 서비스에 연결할 수 없습니다.",
                details={"provider": "kakao_map"},
            ) from exc

        if self._is_quota_exceeded(response):
            raise APIError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                code="KAKAO_TRANSIT_QUOTA_EXCEEDED",
                message="카카오 대중교통 경로 API 사용량 한도를 초과했습니다.",
                details={
                    "provider": "kakao_map",
                    "upstream_status": response.status_code,
                },
            )
        if response.is_error:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_TRANSIT_API_ERROR",
                message="카카오 대중교통 경로 조회 중 외부 서비스 오류가 발생했습니다.",
                details={
                    "provider": "kakao_map",
                    "upstream_status": response.status_code,
                },
            )

        return self._parse_response(
            response,
            origin_latitude=origin_latitude,
            origin_longitude=origin_longitude,
            origin_name=origin_name,
            destination_latitude=destination_latitude,
            destination_longitude=destination_longitude,
            destination_name=destination_name,
        )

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

    @classmethod
    def _parse_response(
        cls,
        response: httpx.Response,
        *,
        origin_latitude: float,
        origin_longitude: float,
        origin_name: str,
        destination_latitude: float,
        destination_longitude: float,
        destination_name: str,
    ) -> PublicTransitRoutesResponse:
        try:
            payload: Any = response.json()
            if not isinstance(payload, dict):
                raise TypeError("response body must be an object")

            route_status = payload["status"]
            if route_status != "OK":
                cls._raise_route_status(str(route_status))

            properties = payload["properties"]
            routes_payload = payload["routes"]
            if not isinstance(properties, dict) or not isinstance(routes_payload, list):
                raise TypeError("invalid Kakao transit response shape")
            if not routes_payload:
                cls._raise_route_status("NO_RESULTS")

            routes = [cls._parse_route(item) for item in routes_payload]
            counts = TransitRouteCountsResponse(
                total=properties["total"],
                bus=properties["bus"],
                subway=properties["subway"],
                bus_and_subway=properties["busAndSubway"],
            )
            if counts.total != len(routes):
                raise ValueError("route count does not match routes")

            return PublicTransitRoutesResponse(
                provider="kakao_map",
                origin=TransitLocationResponse(
                    name=origin_name,
                    latitude=origin_latitude,
                    longitude=origin_longitude,
                ),
                destination=TransitLocationResponse(
                    name=destination_name,
                    latitude=destination_latitude,
                    longitude=destination_longitude,
                ),
                counts=counts,
                routes=routes,
                landing_url=properties["landingURL"],
                note=(
                    "카카오맵이 제공한 대중교통 경로 후보입니다. 출발 시각과 공식 열차 "
                    "시간표를 반영한 막차 탑승 가능 여부는 아직 검증하지 않았습니다."
                ),
            )
        except APIError:
            raise
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KAKAO_TRANSIT_INVALID_RESPONSE",
                message="카카오 대중교통 경로 응답을 처리할 수 없습니다.",
                details={"provider": "kakao_map"},
            ) from exc

    @classmethod
    def _parse_route(cls, route: Any) -> TransitRouteResponse:
        if not isinstance(route, dict):
            raise TypeError("route must be an object")
        properties = route["properties"]
        steps_payload = route["steps"]
        if not isinstance(properties, dict) or not isinstance(steps_payload, list):
            raise TypeError("invalid route shape")

        route_mode = cls._ROUTE_MODES[properties["type"]]
        fare_payload = properties["fare"]
        if not isinstance(fare_payload, dict):
            raise TypeError("fare must be an object")

        return TransitRouteResponse(
            mode=route_mode,
            total_distance_m=properties["totalDistance"],
            total_duration_sec=properties["totalTime"],
            transfers=properties["transfers"],
            fare=TransitFareResponse(
                value=fare_payload.get("value"),
                minimum=fare_payload.get("min"),
                maximum=fare_payload.get("max"),
            ),
            steps=[cls._parse_step(item) for item in steps_payload],
        )

    @classmethod
    def _parse_step(cls, step: Any) -> TransitStepResponse:
        if not isinstance(step, dict):
            raise TypeError("step must be an object")
        properties = step["properties"]
        path = step["path"]
        if not isinstance(properties, dict) or not isinstance(path, dict):
            raise TypeError("invalid step shape")

        stops_payload = properties.get("stops", [])
        vehicles_payload = properties.get("vehicles", [])
        points_payload = path.get("points", [])
        if not all(isinstance(item, list) for item in (stops_payload, vehicles_payload, points_payload)):
            raise TypeError("invalid step collection")

        points: list[list[float]] = []
        for point in points_payload:
            if not isinstance(point, list) or len(point) != 2:
                raise TypeError("route point must be an [x, y] pair")
            longitude, latitude = float(point[0]), float(point[1])
            if not math.isfinite(longitude) or not math.isfinite(latitude):
                raise ValueError("route point must be finite")
            if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
                raise ValueError("route point is out of range")
            normalized = [latitude, longitude]
            if not points or points[-1] != normalized:
                points.append(normalized)

        return TransitStepResponse(
            mode=cls._STEP_MODES[properties["type"]],
            guidance=properties["guidance"],
            distance_m=properties["distance"],
            duration_sec=properties["time"],
            stops=[cls._parse_stop(item) for item in stops_payload],
            vehicles=[cls._parse_vehicle(item) for item in vehicles_payload],
            route_points=points,
        )

    @staticmethod
    def _parse_stop(stop: Any) -> TransitStopResponse:
        if not isinstance(stop, dict):
            raise TypeError("stop must be an object")
        return TransitStopResponse(name=stop["name"])

    @staticmethod
    def _parse_vehicle(vehicle: Any) -> TransitVehicleResponse:
        if not isinstance(vehicle, dict):
            raise TypeError("vehicle must be an object")
        return TransitVehicleResponse(name=vehicle["name"], type=vehicle["type"])

    @staticmethod
    def _raise_route_status(route_status: str) -> None:
        if route_status in {"EQUAL_POINTS", "INVALID_REQUEST"}:
            raise APIError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="TRANSIT_ROUTE_INVALID_REQUEST",
                message="대중교통 경로를 조회할 수 없는 출발지 또는 목적지입니다.",
                details={"provider": "kakao_map", "provider_status": route_status},
            )
        if route_status in {"STARTNODES_NULL", "ENDNODES_NULL", "NO_RESULTS"}:
            raise APIError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="TRANSIT_ROUTE_NOT_FOUND",
                message="요청한 출발지와 목적지 사이의 대중교통 경로를 찾을 수 없습니다.",
                details={"provider": "kakao_map", "provider_status": route_status},
            )
        raise ValueError(f"unknown Kakao transit status: {route_status}")
