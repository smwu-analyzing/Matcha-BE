from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, TypeVar

import httpx
from fastapi import status

from app.core.exceptions import APIError

_MODES = {1: "subway", 2: "bus", 3: "walk"}
_NO_ROUTE_CODES = {"3", "4", "5", "6", "-98", "-99"}
T = TypeVar("T")


@dataclass(frozen=True)
class OdsayLeg:
    mode: str
    minutes: int
    start_name: str | None
    end_name: str | None
    start_id: int | None
    end_id: int | None
    line_name: str | None


@dataclass(frozen=True)
class OdsayPath:
    path_type: int
    total_minutes: int
    payment: int | None
    legs: tuple[OdsayLeg, ...]


@dataclass(frozen=True)
class OdsayTrainLeg:
    mode: str
    minutes: int | None
    line_name: str | None
    start_name: str | None
    end_name: str | None
    departure_time: str | None
    arrival_time: str | None


@dataclass(frozen=True)
class OdsayLastTrain:
    departure_time: str
    arrival_time: str
    legs: tuple[OdsayTrainLeg, ...]


class OdsayClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.odsay.com/v1/api",
        timeout_seconds: float = 8.0,
        cache_ttl_seconds: float = 43200.0,
        cache_max_entries: int = 256,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if cache_max_entries < 1:
            raise ValueError("cache_max_entries must be positive")
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = cache_ttl_seconds
        self.cache_max_entries = cache_max_entries
        self.transport = transport
        self._cache: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()

    async def search_paths(
        self,
        *,
        origin_latitude: float,
        origin_longitude: float,
        destination_latitude: float,
        destination_longitude: float,
    ) -> list[OdsayPath]:
        params = {
            "SX": round(origin_longitude, 6),
            "SY": round(origin_latitude, 6),
            "EX": round(destination_longitude, 6),
            "EY": round(destination_latitude, 6),
            "SearchType": 0,
        }
        return await self._get("searchPubTransPathT", params, self._parse_paths)

    async def get_last_trains(
        self,
        *,
        start_station_id: int,
        end_station_id: int,
        day: int,
    ) -> tuple[OdsayLastTrain, ...]:
        params = {
            "SID": start_station_id,
            "EID": end_station_id,
            "MODE": 4,
            "DAY": day,
        }
        return await self._get("subwayPathSchedule", params, self._parse_last_trains)

    async def _get(
        self,
        endpoint: str,
        params: dict[str, Any],
        parse: Callable[[dict[str, Any]], T],
    ) -> T:
        cache_key = (endpoint, *sorted(params.items()))
        now = monotonic()
        self._evict_expired(now)
        cached = self._cache.get(cache_key)
        if cached is not None and cached[0] > now:
            self._cache.move_to_end(cache_key)
            return cached[1]

        if not self.api_key:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="ODSAY_NOT_CONFIGURED",
                message="ODsay API 키가 설정되지 않았습니다.",
                details={"provider": "odsay"},
            )
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                response = await client.get(
                    f"{self.base_url}/{endpoint}",
                    params={**params, "apiKey": self.api_key},
                )
        except httpx.TimeoutException as exc:
            raise APIError(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                code="ODSAY_TIMEOUT",
                message="ODsay 응답 시간이 초과되었습니다.",
                details={"provider": "odsay"},
            ) from exc
        except httpx.RequestError as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="ODSAY_UNAVAILABLE",
                message="ODsay 서비스에 연결할 수 없습니다.",
                details={"provider": "odsay"},
            ) from exc

        try:
            payload: Any = response.json()
        except ValueError:
            payload = None
        if response.is_error or not isinstance(payload, dict):
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="ODSAY_API_ERROR",
                message="ODsay 조회 중 외부 서비스 오류가 발생했습니다.",
                details={"provider": "odsay", "upstream_status": response.status_code},
            )

        if payload.get("error") is not None:
            provider_code = self._error_code(payload["error"])
            if provider_code in _NO_ROUTE_CODES:
                raise APIError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TRANSIT_ROUTE_NOT_FOUND",
                    message="대중교통 경로를 찾을 수 없습니다.",
                    details={"provider": "odsay", "provider_code": provider_code},
                )
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="ODSAY_API_ERROR",
                message="ODsay 조회 중 외부 서비스 오류가 발생했습니다.",
                details={"provider": "odsay", "provider_code": provider_code},
            )

        result = payload.get("result")
        if not isinstance(result, dict):
            raise self._invalid_response()
        try:
            parsed = parse(result)
        except (KeyError, TypeError, ValueError) as exc:
            raise self._invalid_response() from exc
        if self.cache_ttl_seconds > 0:
            self._cache[cache_key] = (monotonic() + self.cache_ttl_seconds, parsed)
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self.cache_max_entries:
                self._cache.popitem(last=False)
        return parsed

    def _evict_expired(self, now: float) -> None:
        expired = [key for key, value in self._cache.items() if value[0] <= now]
        for key in expired:
            self._cache.pop(key, None)

    @staticmethod
    def _error_code(error: Any) -> str | None:
        item = error[0] if isinstance(error, list) and error else error
        if isinstance(item, dict) and item.get("code") is not None:
            return str(item["code"])
        return None

    @staticmethod
    def _invalid_response() -> APIError:
        return APIError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ODSAY_INVALID_RESPONSE",
            message="ODsay 응답을 처리할 수 없습니다.",
            details={"provider": "odsay"},
        )

    @staticmethod
    def _parse_paths(result: dict[str, Any]) -> list[OdsayPath]:
        return [OdsayClient._parse_path(item) for item in result["path"]]

    @staticmethod
    def _parse_last_trains(result: dict[str, Any]) -> tuple[OdsayLastTrain, ...]:
        if str(result.get("notificationCode", "0")) == "2":
            return ()
        return tuple(OdsayClient._parse_last_train(item) for item in result.get("path") or [])

    @staticmethod
    def _parse_last_train(item: Any) -> OdsayLastTrain:
        info = item["info"]
        return OdsayLastTrain(
            departure_time=str(info["departureTime"]),
            arrival_time=str(info["arrivalTime"]),
            legs=tuple(
                OdsayTrainLeg(
                    mode=(
                        "subway" if str(sub.get("movingType")) == "1" else "transfer"
                    ),
                    minutes=sub.get("sectionTime"),
                    line_name=sub.get("laneName"),
                    start_name=sub.get("startName"),
                    end_name=sub.get("endName"),
                    departure_time=sub.get("departureTime"),
                    arrival_time=sub.get("arrivalTime"),
                )
                for sub in item.get("subPath") or []
                if str(sub.get("movingType")) in {"1", "2"}
            ),
        )

    @staticmethod
    def _parse_path(item: Any) -> OdsayPath:
        info = item["info"]
        return OdsayPath(
            path_type=int(item["pathType"]),
            total_minutes=int(info["totalTime"]),
            payment=info.get("payment"),
            legs=tuple(OdsayClient._parse_leg(sub) for sub in item["subPath"]),
        )

    @staticmethod
    def _parse_leg(sub: Any) -> OdsayLeg:
        lanes = sub.get("lane") or [{}]
        lane = lanes[0]
        return OdsayLeg(
            mode=_MODES[int(sub["trafficType"])],
            minutes=int(sub["sectionTime"]),
            start_name=sub.get("startName"),
            end_name=sub.get("endName"),
            start_id=sub.get("startID"),
            end_id=sub.get("endID"),
            line_name=lane.get("name") or lane.get("busNo"),
        )
