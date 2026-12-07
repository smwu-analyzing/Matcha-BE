from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import takewhile
from typing import Literal
from zoneinfo import ZoneInfo

import holidays

from app.clients.odsay import OdsayClient, OdsayLastTrain, OdsayPath
from app.core.exceptions import APIError

SEOUL = ZoneInfo("Asia/Seoul")
SERVICE_DAY_START_HOUR = 4
MAX_CANDIDATES = 3
KOREAN_HOLIDAYS = holidays.country_holidays("KR")

LastTrainStatus = Literal["available", "missed", "unknown"]


@dataclass(frozen=True)
class LastTrainCheck:
    status: LastTrainStatus
    reason: str | None
    path: OdsayPath | None
    last_train: OdsayLastTrain | None = None
    boarding_station: str | None = None
    station_arrival_at: datetime | None = None
    last_departure_at: datetime | None = None


async def check_last_train(
    client: OdsayClient,
    *,
    origin_latitude: float,
    origin_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    exit_at: datetime,
) -> LastTrainCheck:
    try:
        paths = await client.search_paths(
            origin_latitude=origin_latitude,
            origin_longitude=origin_longitude,
            destination_latitude=destination_latitude,
            destination_longitude=destination_longitude,
        )
    except APIError as exc:
        return LastTrainCheck(status="unknown", reason=exc.code, path=None)
    if not paths:
        return LastTrainCheck(status="unknown", reason="TRANSIT_ROUTE_NOT_FOUND", path=None)

    candidates = [item for item in paths if _is_subway_only(item)][:MAX_CANDIDATES]
    if not candidates:
        return LastTrainCheck(status="unknown", reason="BUS_ROUTE", path=paths[0])

    checks: list[LastTrainCheck] = []
    for path in candidates:
        check = await _check_path(client, path, exit_at)
        if check.status == "available":
            return check
        checks.append(check)
    unknown = next((check for check in checks if check.status == "unknown"), None)
    return unknown or max(
        checks,
        key=lambda check: check.last_departure_at - check.station_arrival_at,
    )


async def _check_path(
    client: OdsayClient, path: OdsayPath, exit_at: datetime
) -> LastTrainCheck:
    subway_legs = [leg for leg in path.legs if leg.mode == "subway"]
    walk_minutes = sum(
        leg.minutes for leg in takewhile(lambda leg: leg.mode != "subway", path.legs)
    )
    station_arrival_at = exit_at.astimezone(SEOUL) + timedelta(minutes=walk_minutes)
    service_date = (station_arrival_at - timedelta(hours=SERVICE_DAY_START_HOUR)).date()

    try:
        last_trains = await client.get_last_trains(
            start_station_id=subway_legs[0].start_id,
            end_station_id=subway_legs[-1].end_id,
            day=_day_type(service_date),
        )
    except APIError as exc:
        return LastTrainCheck(status="unknown", reason=exc.code, path=path)
    if not last_trains:
        return LastTrainCheck(status="unknown", reason="LAST_TRAIN_NOT_FOUND", path=path)

    last_train = max(
        last_trains,
        key=lambda train: _service_time(service_date, train.departure_time),
    )
    last_departure_at = _service_time(service_date, last_train.departure_time)
    return LastTrainCheck(
        status="available" if station_arrival_at <= last_departure_at else "missed",
        reason=None,
        path=path,
        last_train=last_train,
        boarding_station=subway_legs[0].start_name,
        station_arrival_at=station_arrival_at,
        last_departure_at=last_departure_at,
    )


def _is_subway_only(path: OdsayPath) -> bool:
    modes = {leg.mode for leg in path.legs}
    return "subway" in modes and modes <= {"subway", "walk"}


def _day_type(service_date: date) -> int:
    if service_date.weekday() == 6 or service_date in KOREAN_HOLIDAYS:
        return 3
    if service_date.weekday() == 5:
        return 2
    return 1


def _service_time(service_date: date, value: str) -> datetime:
    hour, minute, *rest = (int(part) for part in value.split(":"))
    if hour < SERVICE_DAY_START_HOUR:
        hour += 24
    start = datetime.combine(service_date, time(), tzinfo=SEOUL)
    return start + timedelta(hours=hour, minutes=minute, seconds=rest[0] if rest else 0)
