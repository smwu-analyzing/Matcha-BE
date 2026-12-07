import asyncio
import threading
from collections import Counter
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4
from xml.sax.saxutils import escape

import httpx
import pytest
from fastapi.testclient import TestClient
from geoalchemy2.elements import WKTElement
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes import performance_notifications as performance_notification_routes
from app.api.routes.exit_recommendations import get_odsay_client
from app.api.routes.performance_notifications import get_notification_clock
from app.api.routes.performances import get_kakao_mobility_client, get_kopis_client
from app.clients.kopis import KopisClient
from app.clients.odsay import OdsayClient
from app.main import app
from app.models import NotificationJob, Performance, PerformanceAIInput, Venue
from app.schemas.routes import DrivingRouteResponse, DrivingRouteSummary
from app.services import end_time_prediction
from app.services.performance_resolve import build_resolution, persist_resolution
from matcha_ai.inference import predict_end_times

KOPIS_ID = "PF900001"
VENUE_ID = "FC001247"

VENUE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<dbs><db>
  <mt10id>{VENUE_ID}</mt10id>
  <fcltynm>올림픽공원 (KSPO DOME(체조경기장))</fcltynm>
  <adres>서울특별시 송파구 올림픽로 424</adres>
  <la>37.5193</la>
  <lo>127.1274</lo>
</db></dbs>
"""


def _detail_xml(
    *,
    kopis_id: str = KOPIS_ID,
    name: str = "2027 ZEROBASEONE WORLD TOUR [HERE & NOW] ENCORE IN SEOUL",
    start: str = "2027.03.12",
    end: str = "2027.03.14",
    cast: str = "제로베이스원",
    schedule: str = "금요일(19:00), 토요일 ~ 일요일(18:00)",
    genre: str = "대중음악",
    state: str = "공연예정",
) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<dbs><db>
  <mt20id>{kopis_id}</mt20id>
  <prfnm>{escape(name)}</prfnm>
  <prfpdfrom>{start}</prfpdfrom>
  <prfpdto>{end}</prfpdto>
  <fcltynm>올림픽공원 (KSPO DOME(체조경기장))</fcltynm>
  <prfcast>{escape(cast)}</prfcast>
  <prfruntime>2시간 30분</prfruntime>
  <genrenm>{genre}</genrenm>
  <prfstate>{state}</prfstate>
  <mt10id>{VENUE_ID}</mt10id>
  <dtguidance>{escape(schedule)}</dtguidance>
</db></dbs>
"""


class FakeKopis:
    def __init__(self, details: dict[str, str] | None = None):
        self.details = details or {KOPIS_ID: _detail_xml()}
        self.calls: Counter[str] = Counter()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for kopis_id, xml in self.details.items():
            if path.endswith(f"/pblprfr/{kopis_id}"):
                self.calls["performance"] += 1
                return httpx.Response(200, content=xml.encode())
        if path.endswith(f"/prfplc/{VENUE_ID}"):
            self.calls["venue"] += 1
            return httpx.Response(200, content=VENUE_XML.encode())
        raise AssertionError(f"unexpected KOPIS path: {path}")


@pytest.fixture
def kopis() -> Generator[FakeKopis, None, None]:
    fake = FakeKopis()
    kopis_client = KopisClient(api_key="test-key", transport=httpx.MockTransport(fake))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client
    yield fake
    app.dependency_overrides.pop(get_kopis_client, None)


def _fresh_kopis(fake: FakeKopis) -> Callable[[], KopisClient]:
    return lambda: KopisClient(api_key="test-key", transport=httpx.MockTransport(fake))


def _resolve(
    client: TestClient, start_at: str, kopis_id: str = KOPIS_ID
) -> httpx.Response:
    return client.post(
        "/api/v1/performances/resolve",
        json={"kopis_id": kopis_id, "scheduled_start_at": start_at},
    )


def _count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def test_resolve_registers_multi_day_session_with_training_inputs(
    client: TestClient, kopis: FakeKopis, db_session: Session
) -> None:
    response = _resolve(client, "2027-03-13T18:00:00+09:00")

    assert response.status_code == 201
    body = response.json()
    assert body["kopis_id"] == KOPIS_ID
    assert datetime.fromisoformat(body["scheduled_start_at"]) == datetime.fromisoformat(
        "2027-03-13T18:00:00+09:00"
    )
    assert body["show_sequence"] == 1
    assert body["artist_name"] == "ZEROBASEONE"
    assert body["venue"]["default_exit_min"] == 10
    assert body["ai_input"] == {
        "artist": "ZEROBASEONE",
        "artist_source": "model_alias",
        "tour_name": "HERE & NOW",
        "tour_name_source": "bracket",
        "concert_type": "concert",
        "tour_show_sequence": 2,
        "tour_show_total": 3,
        "is_final_show": False,
        "kopis_synced_at": body["ai_input"]["kopis_synced_at"],
    }
    assert kopis.calls == Counter(performance=1, venue=1)
    assert _count(db_session, Performance) == 1


def test_resolve_is_idempotent_without_extra_kopis_calls(
    client: TestClient, kopis: FakeKopis, db_session: Session
) -> None:
    first = _resolve(client, "2027-03-13T18:00:00+09:00")
    second = _resolve(client, "2027-03-13T09:00:00Z")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["ai_input"] == first.json()["ai_input"]
    assert kopis.calls == Counter(performance=1, venue=1)
    assert _count(db_session, Performance) == 1
    assert _count(db_session, PerformanceAIInput) == 1


def test_resolve_handles_multiple_sessions_per_day(client: TestClient) -> None:
    fake = FakeKopis(
        {
            KOPIS_ID: _detail_xml(
                start="2027.03.13",
                end="2027.03.14",
                schedule="토요일(14:00, 19:00), 일요일(17:00)",
            )
        }
    )
    app.dependency_overrides[get_kopis_client] = _fresh_kopis(fake)

    matinee = _resolve(client, "2027-03-13T14:00:00+09:00").json()
    evening = _resolve(client, "2027-03-13T19:00:00+09:00").json()
    sunday = _resolve(client, "2027-03-14T17:00:00+09:00").json()

    assert [
        matinee["show_sequence"],
        evening["show_sequence"],
        sunday["show_sequence"],
    ] == [
        1,
        2,
        1,
    ]
    assert [
        item["ai_input"]["tour_show_sequence"] for item in (matinee, evening, sunday)
    ] == [1, 2, 3]
    assert [
        item["ai_input"]["is_final_show"] for item in (matinee, evening, sunday)
    ] == [
        False,
        False,
        True,
    ]
    assert len({matinee["id"], evening["id"], sunday["id"]}) == 3


def test_schedule_change_updates_other_sessions_of_same_performance(
    client: TestClient, kopis: FakeKopis, db_session: Session
) -> None:
    kopis.details[KOPIS_ID] = _detail_xml(end="2027.03.12", schedule="금요일(19:00)")
    friday_id = _resolve(client, "2027-03-12T19:00:00+09:00").json()["id"]
    kopis.details[KOPIS_ID] = _detail_xml(
        end="2027.03.13", schedule="금요일(19:00), 토요일(18:00)"
    )

    saturday = _resolve(client, "2027-03-13T18:00:00+09:00")

    db_session.expire_all()
    friday = db_session.get(PerformanceAIInput, friday_id)
    assert saturday.status_code == 201
    assert saturday.json()["ai_input"]["tour_show_sequence"] == 2
    assert saturday.json()["ai_input"]["is_final_show"] is True
    assert (friday.tour_show_sequence, friday.tour_show_total) == (1, 2)
    assert friday.is_final_show is False

    kopis.details[KOPIS_ID] = _detail_xml(
        start="2027.03.13", end="2027.03.13", schedule="토요일(18:00)"
    )
    db_session.execute(
        update(PerformanceAIInput).values(
            kopis_synced_at=datetime.now(UTC) - timedelta(days=1)
        )
    )
    db_session.commit()
    _resolve(client, "2027-03-13T18:00:00+09:00")

    removed = client.get(f"/api/v1/performances/{friday_id}")
    assert removed.status_code == 200
    assert removed.json()["ai_input"] is None
    assert removed.json()["exit_estimate"] is None
    assert kopis.calls["performance"] == 3


def test_resolve_rejects_session_not_in_kopis_schedule(
    client: TestClient, kopis: FakeKopis, db_session: Session
) -> None:
    response = _resolve(client, "2027-03-13T19:00:00+09:00")

    assert response.status_code == 422
    error = response.json()
    assert error["code"] == "INVALID_PERFORMANCE_SESSION"
    assert error["details"]["available_sessions"] == [
        "2027-03-12T19:00:00+09:00",
        "2027-03-13T18:00:00+09:00",
        "2027-03-14T18:00:00+09:00",
    ]
    assert _count(db_session, Performance) == 0
    assert kopis.calls["venue"] == 0


def test_resolve_rejects_unsupported_artist(
    client: TestClient, db_session: Session
) -> None:
    fake = FakeKopis({KOPIS_ID: _detail_xml(name="성시경 연말 콘서트", cast="성시경")})
    app.dependency_overrides[get_kopis_client] = _fresh_kopis(fake)

    response = _resolve(client, "2027-03-13T18:00:00+09:00")

    assert response.status_code == 422
    assert response.json()["code"] == "ARTIST_UNSUPPORTED"
    assert _count(db_session, Performance) == 0


def test_detail_uses_resolved_inputs_with_real_model(
    client: TestClient, kopis: FakeKopis
) -> None:
    performance_id = _resolve(client, "2027-03-14T18:00:00+09:00").json()["id"]

    body = client.get(f"/api/v1/performances/{performance_id}").json()

    estimate = body["exit_estimate"]
    assert body["ai_input"]["is_final_show"] is True
    assert estimate["prediction_method"] == "baseline3_gbr_weighted"
    assert estimate["same_tour_history_exists"] is True
    assert estimate["model_version"] == "matcha-weighted-hybrid-1.0.0"
    p50 = datetime.fromisoformat(estimate["p50_end_time"])
    p90 = datetime.fromisoformat(estimate["p90_end_time"])
    assert datetime.fromisoformat("2027-03-14T18:00:00+09:00") < p50 <= p90
    assert estimate["default_exit_min"] == 10
    assert datetime.fromisoformat(estimate["estimated_exit_at"]) == p90 + timedelta(minutes=10)


def _register_notifications(
    client: TestClient,
    installation_id: UUID,
    *,
    advance_minutes: int = 10,
    exit_enabled: bool = True,
) -> None:
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={
            "exit_notification_enabled": exit_enabled,
            "advance_minutes": advance_minutes,
        },
    )
    client.put(
        f"/api/v1/push-installations/{installation_id}",
        json={"fid": f"firebase-installation-id-{installation_id}"},
    )


@pytest.fixture
def notification_now() -> Generator[None, None, None]:
    app.dependency_overrides[get_notification_clock] = lambda: lambda: datetime(
        2026, 12, 7, tzinfo=UTC
    )
    yield
    app.dependency_overrides.pop(get_notification_clock, None)


def _notification_odsay(
    departure_time: str | None,
    *,
    bus_only: bool = False,
    on_request: Callable[[], None] | None = None,
) -> OdsayClient:
    path = {
        "pathType": 2 if bus_only else 1,
        "info": {"totalTime": 45, "payment": 1550},
        "subPath": (
            [
                {
                    "trafficType": 2,
                    "sectionTime": 45,
                    "lane": [{"busNo": "3412"}],
                }
            ]
            if bus_only
            else [
                {"trafficType": 3, "sectionTime": 8},
                {
                    "trafficType": 1,
                    "sectionTime": 32,
                    "startName": "올림픽공원",
                    "endName": "서울역",
                    "startID": 2512,
                    "endID": 426,
                    "lane": [{"name": "수도권 5호선"}],
                },
                {"trafficType": 3, "sectionTime": 5},
            ]
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if on_request is not None:
            on_request()
        if request.url.path.endswith("/searchPubTransPathT"):
            return httpx.Response(200, json={"result": {"path": [path]}})
        assert departure_time is not None
        return httpx.Response(
            200,
            json={
                "result": {
                    "notificationCode": 0,
                    "path": [
                        {
                            "info": {
                                "departureTime": departure_time,
                                "arrivalTime": "23:59:00",
                            },
                            "subPath": [
                                {
                                    "movingType": 1,
                                    "laneName": "5호선",
                                    "startName": "올림픽공원",
                                    "endName": "서울역",
                                    "departureTime": departure_time,
                                    "arrivalTime": "23:59:00",
                                }
                            ],
                        }
                    ],
                }
            },
        )

    return OdsayClient(
        api_key="test-key",
        cache_ttl_seconds=0,
        transport=httpx.MockTransport(handler),
    )


def test_ai_exit_notification_is_scheduled_and_updated(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    path = f"/api/v1/performances/{performance_id}/notifications/exit"

    first = client.post(
        path,
        json={
            "installation_id": str(installation_id),
            "click_url": "https://smwu-matcha.vercel.app/return",
        },
    )
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"advance_minutes": 20},
    )
    updated = client.post(path, json={"installation_id": str(installation_id)})

    assert first.status_code == 200
    assert updated.status_code == 200
    first_body = first.json()
    updated_body = updated.json()
    reference_at = datetime.fromisoformat(updated_body["reference_at"])
    assert datetime.fromisoformat(first_body["scheduled_at"]) == reference_at - timedelta(
        minutes=10
    )
    assert datetime.fromisoformat(updated_body["scheduled_at"]) == reference_at - timedelta(
        minutes=20
    )
    assert updated_body["notification_id"] == first_body["notification_id"]
    assert updated_body["notification_type"] == "exit"
    assert db_session.scalar(select(func.count(NotificationJob.id))) == 1


def test_ai_exit_notification_can_be_cancelled(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    client.post(
        f"/api/v1/performances/{performance_id}/notifications/exit",
        json={"installation_id": str(installation_id)},
    )

    response = client.delete(
        f"/api/v1/performances/{performance_id}/notifications/exit/{installation_id}"
    )

    assert response.status_code == 204
    job = db_session.scalar(select(NotificationJob))
    db_session.refresh(job)
    assert job.status == "cancelled"


def test_processing_exit_notification_cannot_be_cancelled_or_rearmed(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    path = f"/api/v1/performances/{performance_id}/notifications/exit"
    scheduled = client.post(path, json={"installation_id": str(installation_id)})
    job = db_session.scalar(select(NotificationJob))
    assert job is not None
    job.status = "processing"
    job.claim_token = uuid4()
    job.claimed_at = datetime(2026, 12, 7, tzinfo=UTC)
    db_session.commit()

    cancelled = client.delete(f"{path}/{installation_id}")
    rearmed = client.post(path, json={"installation_id": str(installation_id)})

    assert scheduled.status_code == 200
    assert cancelled.status_code == 409
    assert cancelled.json()["code"] == "EXIT_NOTIFICATION_ALREADY_PROCESSING"
    assert rearmed.status_code == 200
    assert rearmed.json()["notification_id"] == scheduled.json()["notification_id"]
    assert rearmed.json()["status"] == "processing"
    assert db_session.scalar(select(func.count(NotificationJob.id))) == 1


def test_ai_exit_notification_requires_preference_and_active_push(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    path = f"/api/v1/performances/{performance_id}/notifications/exit"

    missing_preference = client.post(
        path, json={"installation_id": str(installation_id)}
    )
    client.put(
        f"/api/v1/notification-preferences/{installation_id}", json={}
    )
    missing_push = client.post(path, json={"installation_id": str(installation_id)})

    assert missing_preference.status_code == 409
    assert missing_preference.json()["code"] == "NOTIFICATION_PREFERENCE_NOT_FOUND"
    assert missing_push.status_code == 409
    assert missing_push.json()["code"] == "PUSH_INSTALLATION_NOT_ACTIVE"


def test_ai_exit_notification_rejects_disabled_setting_and_missing_exit_time(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=None))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id, exit_enabled=False)
    path = f"/api/v1/performances/{performance_id}/notifications/exit"

    no_exit_time = client.post(path, json={"installation_id": str(installation_id)})
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    disabled = client.post(path, json={"installation_id": str(installation_id)})

    assert no_exit_time.status_code == 422
    assert no_exit_time.json()["code"] == "EXIT_TIME_NOT_AVAILABLE"
    assert disabled.status_code == 409
    assert disabled.json()["code"] == "EXIT_NOTIFICATION_DISABLED"


def test_ai_exit_notification_rejects_invalid_click_url_and_past_schedule(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    path = f"/api/v1/performances/{performance_id}/notifications/exit"

    invalid_url = client.post(
        path,
        json={
            "installation_id": str(installation_id),
            "click_url": "http://example.com/return",
        },
    )
    app.dependency_overrides[get_notification_clock] = lambda: lambda: datetime(
        2028, 1, 1, tzinfo=UTC
    )
    past_schedule = client.post(path, json={"installation_id": str(installation_id)})

    assert invalid_url.status_code == 422
    assert invalid_url.json()["code"] == "REQUEST_VALIDATION_ERROR"
    assert invalid_url.json()["details"]["errors"][0]["loc"] == [
        "body",
        "click_url",
    ]
    assert "input" not in invalid_url.json()["details"]["errors"][0]
    assert past_schedule.status_code == 422
    assert past_schedule.json()["code"] == "EXIT_NOTIFICATION_TIME_ALREADY_PASSED"


def test_ai_exit_notification_reads_clock_after_prediction(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    prediction_finished = False
    real_predict = performance_notification_routes.predict_resolved_end_time

    def predict(*args, **kwargs):
        nonlocal prediction_finished
        result = real_predict(*args, **kwargs)
        prediction_finished = True
        return result

    def clock() -> datetime:
        assert prediction_finished is True
        return datetime(2026, 12, 7, tzinfo=UTC)

    monkeypatch.setattr(
        performance_notification_routes,
        "predict_resolved_end_time",
        predict,
    )
    app.dependency_overrides[get_notification_clock] = lambda: clock

    response = client.post(
        f"/api/v1/performances/{performance_id}/notifications/exit",
        json={"installation_id": str(installation_id)},
    )

    assert response.status_code == 200


def test_last_train_risk_notification_is_scheduled_updated_and_cancelled(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    test_engine,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)

    def assert_db_connection_released() -> None:
        assert test_engine.pool.checkedout() == 0

    app.dependency_overrides[performance_notification_routes.get_odsay_client] = (
        lambda: _notification_odsay(
            "20:30:00",
            on_request=assert_db_connection_released,
        )
    )
    path = f"/api/v1/performances/{performance_id}/notifications/last-train-risk"
    payload = {
        "installation_id": str(installation_id),
        "destination": {
            "latitude": 37.5547,
            "longitude": 126.9706,
            "name": "서울역",
        },
        "click_url": "https://smwu-matcha.vercel.app/return",
    }

    first = client.post(path, json=payload)
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"advance_minutes": 20},
    )
    updated = client.post(path, json=payload)

    assert first.status_code == 200
    assert updated.status_code == 200
    first_body = first.json()
    updated_body = updated.json()
    assert first_body["scheduled"] is True
    assert first_body["risk"] == "danger"
    assert first_body["notification_type"] == "last_train_risk"
    assert first_body["last_train"]["status"] == "missed"
    assert [leg["mode"] for leg in first_body["route"]] == [
        "walk",
        "subway",
        "walk",
    ]
    assert updated_body["notification_id"] == first_body["notification_id"]
    reference_at = datetime.fromisoformat(updated_body["reference_at"])
    assert datetime.fromisoformat(first_body["scheduled_at"]) == (
        reference_at - timedelta(minutes=10)
    )
    assert datetime.fromisoformat(updated_body["scheduled_at"]) == (
        reference_at - timedelta(minutes=20)
    )
    assert db_session.scalar(select(func.count(NotificationJob.id))) == 1

    cancelled = client.delete(f"{path}/{installation_id}")

    assert cancelled.status_code == 204
    job = db_session.scalar(select(NotificationJob))
    db_session.refresh(job)
    assert job.status == "cancelled"


def test_safe_or_unknown_last_train_analysis_does_not_create_stale_job(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    path = f"/api/v1/performances/{performance_id}/notifications/last-train-risk"
    payload = {
        "installation_id": str(installation_id),
        "destination": {
            "latitude": 37.5547,
            "longitude": 126.9706,
            "name": "서울역",
        },
    }
    app.dependency_overrides[performance_notification_routes.get_odsay_client] = (
        lambda: _notification_odsay("20:30:00")
    )
    risky = client.post(path, json=payload)
    assert risky.status_code == 200 and risky.json()["scheduled"] is True
    job = db_session.scalar(select(NotificationJob))
    original_scheduled_at = job.scheduled_at

    app.dependency_overrides[performance_notification_routes.get_odsay_client] = (
        lambda: _notification_odsay(None, bus_only=True)
    )
    unknown = client.post(path, json=payload)

    assert unknown.status_code == 422
    assert unknown.json()["code"] == "LAST_TRAIN_RISK_NOT_AVAILABLE"
    assert unknown.json()["details"]["reason"] == "BUS_ROUTE"
    db_session.refresh(job)
    assert job.status == "pending"
    assert job.scheduled_at == original_scheduled_at

    app.dependency_overrides[performance_notification_routes.get_odsay_client] = (
        lambda: _notification_odsay("23:50:00")
    )
    safe = client.post(path, json=payload)

    assert safe.status_code == 200
    assert safe.json()["risk"] == "safe"
    assert safe.json()["scheduled"] is False
    assert safe.json()["notification_id"] is None
    db_session.refresh(job)
    assert job.status == "cancelled"


def test_sent_last_train_notification_rejects_changed_destination(
    client: TestClient,
    kopis: FakeKopis,
    db_session: Session,
    notification_now: None,
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    installation_id = uuid4()
    _register_notifications(client, installation_id)
    app.dependency_overrides[performance_notification_routes.get_odsay_client] = (
        lambda: _notification_odsay("20:30:00")
    )
    path = f"/api/v1/performances/{performance_id}/notifications/last-train-risk"
    payload = {
        "installation_id": str(installation_id),
        "destination": {
            "latitude": 37.5547,
            "longitude": 126.9706,
            "name": "서울역",
        },
    }
    scheduled = client.post(path, json=payload)
    job = db_session.scalar(select(NotificationJob))
    assert job is not None
    job.status = "sent"
    job.sent_at = datetime(2026, 12, 8, tzinfo=UTC)
    db_session.commit()

    identical = client.post(path, json=payload)
    changed = client.post(
        path,
        json={
            **payload,
            "destination": {**payload["destination"], "name": "용산역"},
        },
    )

    assert scheduled.status_code == 200
    assert identical.status_code == 200
    assert identical.json()["notification_id"] == scheduled.json()["notification_id"]
    assert identical.json()["status"] == "sent"
    assert changed.status_code == 409
    assert changed.json()["code"] == (
        "LAST_TRAIN_RISK_NOTIFICATION_STATE_CONFLICT"
    )
    db_session.refresh(job)
    assert job.body.startswith("서울역행")


def test_exit_recommendation_compares_exit_time_with_last_train(
    client: TestClient, kopis: FakeKopis
) -> None:
    performance_id = _resolve(client, "2027-03-14T18:00:00+09:00").json()["id"]
    path = {
        "pathType": 1,
        "info": {"totalTime": 45, "payment": 1550},
        "subPath": [
            {"trafficType": 3, "sectionTime": 8},
            {
                "trafficType": 1,
                "sectionTime": 32,
                "startName": "올림픽공원",
                "endName": "서울역",
                "startID": 2512,
                "endID": 426,
                "lane": [{"name": "수도권 5호선"}],
            },
            {"trafficType": 3, "sectionTime": 5},
        ],
    }
    trains = [
        {
            "movingType": 1,
            "laneName": "5호선",
            "startName": "올림픽공원",
            "endName": "동대문역사문화공원",
        },
        {
            "movingType": 2,
            "sectionTime": 7,
            "startName": "동대문역사문화공원",
            "endName": "동대문역사문화공원",
        },
        {
            "movingType": 1,
            "laneName": "4호선",
            "startName": "동대문역사문화공원",
            "endName": "서울역",
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/searchPubTransPathT"):
            return httpx.Response(200, json={"result": {"path": [path]}})
        return httpx.Response(
            200,
            json={
                "result": {
                    "notificationCode": 0,
                    "path": [
                        {
                            "info": {
                                "departureTime": "23:59:00",
                                "arrivalTime": "00:40:00",
                            },
                            "subPath": trains,
                        }
                    ],
                }
            },
        )

    odsay = OdsayClient(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    app.dependency_overrides[get_odsay_client] = lambda: odsay

    response = client.post(
        "/api/v1/exit-recommendations",
        json={
            "performance_id": performance_id,
            "destination": {
                "latitude": 37.5547,
                "longitude": 126.9706,
                "name": "서울역",
            },
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["risk"] == "safe"
    assert body["last_train"]["status"] == "available"
    assert datetime.fromisoformat(body["latest_leave_at"]) == datetime.fromisoformat(
        "2027-03-14T23:41:00+09:00"
    )
    assert body["recommended_exit_at"] == body["exit_estimate"]["p90_end_time"]
    assert [leg["mode"] for leg in body["route"]] == [
        "walk",
        "subway",
        "transfer",
        "subway",
        "walk",
    ]
    assert body["route"][2]["minutes"] == 7


def _legacy_performance(db: Session, artist_name: str, concert_name: str) -> int:
    venue = Venue(
        name="올림픽공원 (KSPO DOME(체조경기장))",
        address="서울특별시 송파구 올림픽로 424",
        location=WKTElement("POINT(127.1275 37.5192)", srid=4326),
        kopis_venue_id="FC-LEGACY",
    )
    db.add(venue)
    db.flush()
    performance = Performance(
        venue_id=venue.id,
        artist_name=artist_name,
        concert_name=concert_name,
        performance_type="concert",
        performance_date=date(2027, 3, 13),
        scheduled_start_at=datetime.fromisoformat("2027-03-13T18:00:00+09:00"),
        show_sequence=1,
        kopis_id="PF-LEGACY",
        status="scheduled",
    )
    db.add(performance)
    db.commit()
    return performance.id


@pytest.fixture
def model_inputs(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    captured: list[dict] = []

    def capture(model, concert):
        captured.append(concert)
        return predict_end_times(model, concert)

    monkeypatch.setattr(end_time_prediction, "predict_end_times", capture)
    return captured


def test_resolved_inputs_are_used_and_cannot_be_overridden(
    client: TestClient, kopis: FakeKopis, model_inputs: list[dict]
) -> None:
    performance_id = _resolve(client, "2027-03-14T18:00:00+09:00").json()["id"]
    url = f"/api/v1/performances/{performance_id}"

    same = client.get(
        url,
        params={
            "tour_name": "HERE & NOW",
            "concert_type": "concert",
            "is_final_show": "true",
        },
    )
    conflict = client.get(url, params={"tour_name": "OTHER TOUR"})

    assert same.status_code == 200
    assert model_inputs[0]["artist"] == "ZEROBASEONE"
    assert model_inputs[0]["tour_name"] == "HERE & NOW"
    assert model_inputs[0]["show_sequence"] == 3
    assert model_inputs[0]["is_final_show"] is True
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "AI_INPUT_CONFLICT"
    assert conflict.json()["details"]["conflicts"]["tour_name"] == {
        "query": "OTHER TOUR",
        "resolved": "HERE & NOW",
    }
    assert len(model_inputs) == 1


def test_unresolved_performance_requires_resolve_for_prediction(
    client: TestClient, db_session: Session, model_inputs: list[dict]
) -> None:
    performance_id = _legacy_performance(
        db_session, "제로베이스원", "ZEROBASEONE WORLD TOUR: HERE & NOW [서울]"
    )
    url = f"/api/v1/performances/{performance_id}"

    plain = client.get(url)
    queried = client.get(
        url,
        params={
            "tour_name": "HERE & NOW",
            "concert_type": "concert",
            "is_final_show": "false",
        },
    )

    assert plain.status_code == 200
    assert plain.json()["exit_estimate"] is None
    assert queried.status_code == 422
    assert queried.json()["code"] == "AI_INPUT_NOT_RESOLVED"
    assert model_inputs == []


class FakeRoute:
    def __init__(self) -> None:
        self.departure_at: datetime | None = None

    async def get_future_route(self, **kwargs) -> DrivingRouteResponse:
        self.departure_at = kwargs["departure_at"]
        return DrivingRouteResponse(
            provider="kakao_mobility",
            departure_at=kwargs["departure_at"],
            arrival_estimate_at=kwargs["departure_at"] + timedelta(minutes=40),
            origin_name=kwargs["origin_name"],
            destination_name=kwargs["destination_name"],
            origin={
                "latitude": kwargs["origin_latitude"],
                "longitude": kwargs["origin_longitude"],
            },
            destination={
                "latitude": kwargs["destination_latitude"],
                "longitude": kwargs["destination_longitude"],
            },
            summary=DrivingRouteSummary(distance_m=10000, duration_sec=2400),
            route_points=[],
            navigation_url="https://example.com",
            note="test",
        )


def _route(client: TestClient, performance_id: int, **params) -> httpx.Response:
    return client.get(
        f"/api/v1/performances/{performance_id}/route",
        params={"destination_latitude": 37.5, "destination_longitude": 127.0, **params},
    )


def test_route_uses_resolved_inputs_and_venue_exit_time(
    client: TestClient, kopis: FakeKopis, db_session: Session
) -> None:
    performance_id = _resolve(client, "2027-03-13T18:00:00+09:00").json()["id"]
    db_session.execute(update(Venue).values(default_exit_min=25))
    db_session.commit()
    fake_route = FakeRoute()
    app.dependency_overrides[get_kakao_mobility_client] = lambda: fake_route

    response = _route(client, performance_id)

    assert response.status_code == 200
    estimate = response.json()["exit_estimate"]
    p90 = datetime.fromisoformat(estimate["p90_end_time"])
    assert fake_route.departure_at == p90 + timedelta(minutes=25)
    assert estimate["default_exit_min"] == 25


def test_concurrent_persist_retries_after_unique_conflict(
    test_engine, db_session: Session
) -> None:
    factory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    fake = FakeKopis()
    kopis_client = KopisClient(api_key="test-key", transport=httpx.MockTransport(fake))
    detail = asyncio.run(kopis_client.get_performance(KOPIS_ID))
    venue = asyncio.run(kopis_client.get_venue(VENUE_ID))
    resolution = build_resolution(
        detail, datetime.fromisoformat("2027-03-13T18:00:00+09:00")
    )
    barrier = threading.Barrier(6)

    def persist() -> tuple[int, bool]:
        barrier.wait()
        resolved, created = persist_resolution(
            factory, detail=detail, venue_detail=venue, resolution=resolution
        )
        return resolved.id, created

    with ThreadPoolExecutor(max_workers=6) as executor:
        results = list(executor.map(lambda _: persist(), range(6)))

    assert len({performance_id for performance_id, _ in results}) == 1
    assert [created for _, created in results].count(True) == 1
    assert _count(db_session, Performance) == 1
    assert _count(db_session, PerformanceAIInput) == 1
    assert _count(db_session, Venue) == 1
