from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.clients.odsay import OdsayClient
from app.services.last_train import check_last_train

SEOUL = ZoneInfo("Asia/Seoul")
EXIT_AT = datetime(2026, 12, 12, 23, 40, tzinfo=SEOUL)


def _path(*sub_paths: dict) -> dict:
    return {"pathType": 1, "info": {"totalTime": 40, "payment": 1550}, "subPath": list(sub_paths)}


WALK = {"trafficType": 3, "sectionTime": 8}
SUBWAY = {
    "trafficType": 1,
    "sectionTime": 30,
    "startName": "올림픽공원",
    "endName": "잠실",
    "startID": 2512,
    "endID": 216,
    "lane": [{"name": "수도권 5호선"}],
}
BUS = {"trafficType": 2, "sectionTime": 20, "lane": [{"busNo": "3412"}]}


def _client(paths: list[dict], seen: list[httpx.Request], departure: str = "23:50:00") -> OdsayClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/searchPubTransPathT"):
            return httpx.Response(200, json={"result": {"path": paths}})
        return httpx.Response(
            200,
            json={
                "result": {
                    "notificationCode": 0,
                    "path": [{"info": {"departureTime": departure, "arrivalTime": "00:20:00"}}],
                }
            },
        )

    return OdsayClient(api_key="test+key", transport=httpx.MockTransport(handler))


async def _check(client: OdsayClient):
    return await check_last_train(
        client,
        origin_latitude=37.52,
        origin_longitude=127.12,
        destination_latitude=37.51,
        destination_longitude=127.10,
        exit_at=EXIT_AT,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("departure", "expected"),
    [("23:50:00", "available"), ("23:45:00", "missed"), ("00:10:00", "available")],
)
async def test_subway_route_is_checked_against_last_train(departure, expected):
    seen: list[httpx.Request] = []
    result = await _check(_client([_path(WALK, SUBWAY, WALK)], seen, departure))

    assert result.status == expected
    assert result.boarding_station == "올림픽공원"
    assert result.station_arrival_at == datetime(2026, 12, 12, 23, 48, tzinfo=SEOUL)
    schedule = seen[1].url.params
    assert (schedule["SID"], schedule["EID"], schedule["MODE"], schedule["DAY"]) == ("2512", "216", "4", "2")
    assert schedule["apiKey"] == "test+key"


@pytest.mark.anyio
async def test_bus_route_and_provider_error_are_unknown():
    seen: list[httpx.Request] = []
    result = await _check(_client([_path(WALK, BUS)], seen))
    assert (result.status, result.reason, len(seen)) == ("unknown", "BUS_ROUTE", 1)

    failing = OdsayClient(
        api_key="test-key",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"error": [{"code": "500", "message": "error"}]})
        ),
    )
    result = await _check(failing)
    assert (result.status, result.reason) == ("unknown", "ODSAY_API_ERROR")
