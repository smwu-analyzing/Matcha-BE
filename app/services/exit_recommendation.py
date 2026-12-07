from datetime import datetime, timedelta

from app.services.last_train import LastTrainCheck

RISK_LEVELS = (
    ("p90_end_time", "safe"),
    ("p80_end_time", "caution"),
    ("p50_end_time", "warn"),
)


def recommend_exit(
    exit_estimate: dict, check: LastTrainCheck, exit_at: datetime
) -> dict:
    if check.last_departure_at is None or check.station_arrival_at is None:
        return {
            "risk": "unknown",
            "latest_leave_at": None,
            "recommended_exit_at": None,
        }

    walk = check.station_arrival_at - exit_at
    latest_leave_at = (
        check.last_departure_at
        - walk
        - timedelta(minutes=exit_estimate["default_exit_min"])
    )
    risk = next(
        (
            level
            for key, level in RISK_LEVELS
            if latest_leave_at >= datetime.fromisoformat(exit_estimate[key])
        ),
        "danger",
    )
    p90_end = datetime.fromisoformat(exit_estimate["p90_end_time"])
    return {
        "risk": risk,
        "latest_leave_at": latest_leave_at,
        "recommended_exit_at": min(latest_leave_at, p90_end),
    }


def route_legs(check: LastTrainCheck) -> list[dict]:
    if check.path is None:
        return []
    legs = check.path.legs
    subway = [index for index, leg in enumerate(legs) if leg.mode == "subway"]
    if check.last_train is None or not subway:
        return [_search_leg(leg) for leg in legs]

    trains = [
        {
            "mode": leg.mode,
            "minutes": leg.minutes,
            "line_name": leg.line_name,
            "start_name": leg.start_name,
            "end_name": leg.end_name,
            "departure_time": leg.departure_time,
            "arrival_time": leg.arrival_time,
        }
        for leg in check.last_train.legs
    ]
    return (
        [_search_leg(leg) for leg in legs[: subway[0]]]
        + trains
        + [_search_leg(leg) for leg in legs[subway[-1] + 1 :]]
    )


def _search_leg(leg) -> dict:
    return {
        "mode": leg.mode,
        "minutes": leg.minutes,
        "line_name": leg.line_name,
        "start_name": leg.start_name,
        "end_name": leg.end_name,
    }
