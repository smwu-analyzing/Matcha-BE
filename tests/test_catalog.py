from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from geoalchemy2.elements import WKTElement
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Performance, Venue


@pytest.fixture
def catalog(db_session: Session) -> dict[str, int]:
    venue = Venue(
        name="샘플 공연장",
        address="서울특별시 샘플구 샘플로 1",
        location=WKTElement("POINT(127.1234 37.5678)", srid=4326),
        kopis_venue_id="KOPIS-VENUE-1",
        default_exit_min=20,
        exit_time_config={"standing": {"default": 30}},
    )
    db_session.add(venue)
    db_session.flush()

    first = Performance(
        venue_id=venue.id,
        artist_name="샘플 아이돌",
        concert_name="샘플 투어",
        performance_type="concert",
        performance_date=date(2026, 12, 10),
        scheduled_start_at=datetime(
            2026, 12, 10, 18, 0, tzinfo=ZoneInfo("Asia/Seoul")
        ),
        official_runtime_min=150,
        show_sequence=1,
        kopis_id="KOPIS-CONCERT-1",
        status="scheduled",
    )
    second = Performance(
        venue_id=venue.id,
        artist_name="샘플 아이돌",
        concert_name="샘플 투어",
        performance_type="concert",
        performance_date=date(2026, 12, 11),
        scheduled_start_at=datetime(
            2026, 12, 11, 17, 0, tzinfo=ZoneInfo("Asia/Seoul")
        ),
        official_runtime_min=150,
        show_sequence=2,
        kopis_id="KOPIS-CONCERT-1",
        status="scheduled",
    )
    other = Performance(
        venue_id=venue.id,
        artist_name="다른 아티스트",
        concert_name="다른 공연",
        performance_type="concert",
        performance_date=date(2026, 12, 20),
        scheduled_start_at=datetime(
            2026, 12, 20, 19, 0, tzinfo=ZoneInfo("Asia/Seoul")
        ),
        official_runtime_min=None,
        show_sequence=None,
        kopis_id=None,
        status="cancelled",
    )
    db_session.add_all([first, second, other])
    db_session.commit()

    return {
        "venue_id": venue.id,
        "first_id": first.id,
        "second_id": second.id,
        "other_id": other.id,
    }


def test_list_performances(client: TestClient, catalog: dict[str, int]) -> None:
    response = client.get("/api/v1/performances")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [
        catalog["first_id"],
        catalog["second_id"],
        catalog["other_id"],
    ]
    assert items[0]["venue"]["location"] == {
        "latitude": pytest.approx(37.5678),
        "longitude": pytest.approx(127.1234),
    }
    assert items[0]["scheduled_start_at"].endswith(("Z", "+00:00"))


def test_filter_performances(
    client: TestClient, catalog: dict[str, int]
) -> None:
    response = client.get(
        "/api/v1/performances",
        params={
            "artist_name": "아이돌",
            "date_from": "2026-12-11",
            "date_to": "2026-12-11",
            "status": "scheduled",
        },
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [
        catalog["second_id"]
    ]


def test_get_performance(client: TestClient, catalog: dict[str, int]) -> None:
    response = client.get(
        f"/api/v1/performances/{catalog['first_id']}"
    )

    assert response.status_code == 200
    assert response.json()["concert_name"] == "샘플 투어"
    assert response.json()["venue"]["id"] == catalog["venue_id"]


def test_get_venue_hides_internal_config(
    client: TestClient, catalog: dict[str, int]
) -> None:
    response = client.get(f"/api/v1/venues/{catalog['venue_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["default_exit_min"] == 20
    assert "exit_time_config" not in body


@pytest.mark.parametrize(
    ("path", "resource"),
    [
        ("/api/v1/performances/999999", "performance"),
        ("/api/v1/venues/999999", "venue"),
    ],
)
def test_resource_not_found(
    client: TestClient, path: str, resource: str
) -> None:
    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {
        "code": "RESOURCE_NOT_FOUND",
        "message": "공연 회차를 찾을 수 없습니다."
        if resource == "performance"
        else "공연장을 찾을 수 없습니다.",
        "details": {"resource": resource, "id": 999999},
    }


def test_invalid_date_range(client: TestClient) -> None:
    response = client.get(
        "/api/v1/performances",
        params={"date_from": "2026-12-11", "date_to": "2026-12-10"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_duplicate_performance_is_rejected(
    db_session: Session, catalog: dict[str, int]
) -> None:
    duplicate = Performance(
        venue_id=catalog["venue_id"],
        artist_name="샘플 아이돌",
        concert_name="샘플 투어",
        performance_type="concert",
        performance_date=date(2026, 12, 10),
        scheduled_start_at=datetime(
            2026, 12, 10, 18, 0, tzinfo=ZoneInfo("Asia/Seoul")
        ),
        official_runtime_min=150,
        show_sequence=1,
        kopis_id="KOPIS-CONCERT-1",
        status="scheduled",
    )
    db_session.add(duplicate)

    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
