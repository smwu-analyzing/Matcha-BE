from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.clients.odsay import OdsayClient, OdsayPath
from app.services.exit_recommendation import recommend_exit
from app.services.last_train import LastTrainCheck, check_last_train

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


def _schedule(departure: str) -> dict:
    return {
        "info": {"departureTime": departure, "arrivalTime": "00:20:00"},
        "subPath": [
            {
                "movingType": 1,
                "laneName": "5호선",
                "startName": "올림픽공원",
                "endName": "잠실",
                "departureTime": departure,
                "arrivalTime": "00:20:00",
            }
        ],
    }


def _client(paths: list[dict], seen: list[httpx.Request], departure: str = "23:50:00") -> OdsayClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/searchPubTransPathT"):
            return httpx.Response(200, json={"result": {"path": paths}})
        station_id = request.url.params["SID"]
        if station_id == "8888":
            return httpx.Response(200, json={"error": [{"code": "500", "message": "error"}]})
        schedules = [_schedule("23:45:00")]
        if station_id != "9999":
            schedules.append(_schedule(departure))
        return httpx.Response(200, json={"result": {"notificationCode": 0, "path": schedules}})

    return OdsayClient(api_key="test+key", transport=httpx.MockTransport(handler))


async def _check(client: OdsayClient, exit_at: datetime = EXIT_AT):
    return await check_last_train(
        client,
        origin_latitude=37.52,
        origin_longitude=127.12,
        destination_latitude=37.51,
        destination_longitude=127.10,
        exit_at=exit_at,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("departure", "expected"),
    [("23:50:00", "available"), ("23:46:00", "missed"), ("00:10:00", "available")],
)
async def test_subway_route_is_checked_against_last_train(departure, expected):
    seen: list[httpx.Request] = []
    result = await _check(_client([_path(WALK, SUBWAY, WALK)], seen, departure))

    assert result.status == expected
    assert result.boarding_station == "올림픽공원"
    assert result.last_train.legs[0].line_name == "5호선"
    assert result.station_arrival_at == datetime(2026, 12, 12, 23, 48, tzinfo=SEOUL)
    schedule = seen[1].url.params
    assert (schedule["SID"], schedule["EID"], schedule["MODE"], schedule["DAY"]) == ("2512", "216", "4", "2")
    assert schedule["apiKey"] == "test+key"


@pytest.mark.anyio
async def test_next_candidate_is_checked_on_holiday_schedule():
    seen: list[httpx.Request] = []
    first = _path(WALK, {**SUBWAY, "startID": 9999}, WALK)
    second = _path(WALK, SUBWAY, WALK)
    holiday_exit = datetime(2026, 12, 25, 23, 40, tzinfo=SEOUL)

    result = await _check(_client([first, second], seen), holiday_exit)

    assert result.status == "available"
    assert result.path.legs[1].start_id == 2512
    assert [request.url.params["DAY"] for request in seen[1:]] == ["3", "3"]


@pytest.mark.anyio
async def test_odsay_cache_evicts_least_recently_used_routes_at_size_limit():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"result": {"path": [_path(WALK, SUBWAY, WALK)]}},
        )

    client = OdsayClient(
        api_key="test-key",
        cache_ttl_seconds=3600,
        cache_max_entries=2,
        transport=httpx.MockTransport(handler),
    )
    common = {
        "origin_latitude": 37.52,
        "origin_longitude": 127.12,
        "destination_latitude": 37.51,
    }

    await client.search_paths(**common, destination_longitude=127.10)
    await client.search_paths(**common, destination_longitude=127.11)
    await client.search_paths(**common, destination_longitude=127.12)
    await client.search_paths(**common, destination_longitude=127.10)

    assert len(client._cache) == 2
    assert len(seen) == 4


@pytest.mark.anyio
async def test_missed_candidates_prefer_latest_leave_time():
    near = _path(WALK, {**SUBWAY, "startID": 9999}, WALK)
    far = _path(
        {"trafficType": 3, "sectionTime": 30},
        {**SUBWAY, "startID": 7777},
        WALK,
    )

    result = await _check(_client([far, near], [], "23:47:00"))

    assert result.status == "missed"
    assert result.path.legs[1].start_id == 9999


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

    missed = _path(WALK, {**SUBWAY, "startID": 9999}, WALK)
    failed = _path(WALK, {**SUBWAY, "startID": 8888}, WALK)
    result = await _check(_client([missed, failed], []))
    assert (result.status, result.reason) == ("unknown", "ODSAY_API_ERROR")

    responses = [{"result": {}}, {"result": {"path": [_path(WALK, BUS)]}}]
    flaky = OdsayClient(
        api_key="test-key",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=responses.pop(0))),
    )
    assert (await _check(flaky)).reason == "ODSAY_INVALID_RESPONSE"
    assert (await _check(flaky)).reason == "BUS_ROUTE"


@pytest.mark.parametrize(
    ("departure", "risk", "recommended"),
    [
        ((22, 0), "safe", (21, 40)),
        ((21, 50), "caution", (21, 32)),
        ((21, 30), "warn", (21, 12)),
        ((21, 10), "danger", (20, 52)),
        (None, "unknown", None),
    ],
)
def test_exit_risk_follows_end_time_percentiles(departure, risk, recommended):
    estimate = {
        "p50_end_time": "2026-12-12T21:00:00+09:00",
        "p80_end_time": "2026-12-12T21:20:00+09:00",
        "p90_end_time": "2026-12-12T21:40:00+09:00",
        "default_exit_min": 10,
    }
    exit_at = datetime(2026, 12, 12, 21, 50, tzinfo=SEOUL)
    check = LastTrainCheck(
        status="unknown",
        reason=None,
        path=None,
        station_arrival_at=(
            None
            if departure is None
            else datetime(2026, 12, 12, 21, 58, tzinfo=SEOUL)
        ),
        last_departure_at=(
            None
            if departure is None
            else datetime(2026, 12, 12, *departure, tzinfo=SEOUL)
        ),
    )

    result = recommend_exit(estimate, check, exit_at)

    assert result["risk"] == risk
    expected = (
        None
        if recommended is None
        else datetime(2026, 12, 12, *recommended, tzinfo=SEOUL)
    )
    assert result["recommended_exit_at"] == expected


def test_train_departure_can_limit_exit_time():
    estimate = {
        "p50_end_time": "2026-12-12T21:00:00+09:00",
        "p80_end_time": "2026-12-12T21:20:00+09:00",
        "p90_end_time": "2026-12-12T21:40:00+09:00",
        "default_exit_min": 10,
    }
    check = LastTrainCheck(
        status="available",
        reason=None,
        path=OdsayPath(path_type=1, total_minutes=30, payment=None, legs=()),
        station_arrival_at=datetime(2026, 12, 12, 21, 58, tzinfo=SEOUL),
        last_departure_at=datetime(2026, 12, 12, 22, 0, tzinfo=SEOUL),
    )
    train = datetime(2026, 12, 12, 22, 20, tzinfo=SEOUL)

    result = recommend_exit(
        estimate,
        check,
        datetime(2026, 12, 12, 21, 50, tzinfo=SEOUL),
        train,
    )

    assert (result["risk"], result["limited_by"]) == ("caution", "train")
    assert result["recommended_exit_at"] == datetime(
        2026, 12, 12, 21, 30, tzinfo=SEOUL
    )
