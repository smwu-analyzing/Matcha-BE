from uuid import UUID, uuid4

from fastapi.testclient import TestClient


def _settings(
    *,
    exit_enabled: bool = True,
    last_train_risk_enabled: bool = True,
    advance_minutes: int = 10,
) -> dict[str, object]:
    return {
        "exit_notification_enabled": exit_enabled,
        "last_train_risk_notification_enabled": last_train_risk_enabled,
        "advance_minutes": advance_minutes,
    }


def test_save_and_read_notification_preference(client: TestClient) -> None:
    installation_id = uuid4()

    saved = client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json=_settings(),
    )

    assert saved.status_code == 200
    body = saved.json()
    assert body["installation_id"] == str(installation_id)
    assert body["exit_notification_enabled"] is True
    assert body["last_train_risk_notification_enabled"] is True
    assert body["advance_minutes"] == 10
    assert body["created_at"]
    assert body["updated_at"]

    loaded = client.get(
        f"/api/v1/notification-preferences/{installation_id}"
    )

    assert loaded.status_code == 200
    assert loaded.json() == body


def test_notification_preference_uses_ui_defaults(client: TestClient) -> None:
    installation_id = uuid4()

    response = client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={},
    )

    assert response.status_code == 200
    assert response.json()["exit_notification_enabled"] is True
    assert response.json()["last_train_risk_notification_enabled"] is True
    assert response.json()["advance_minutes"] == 10


def test_save_notification_preference_updates_existing_row(
    client: TestClient,
) -> None:
    installation_id = uuid4()
    path = f"/api/v1/notification-preferences/{installation_id}"
    first = client.put(path, json=_settings())

    updated = client.put(
        path,
        json=_settings(
            exit_enabled=False,
            last_train_risk_enabled=True,
            advance_minutes=20,
        ),
    )

    assert first.status_code == 200
    assert updated.status_code == 200
    assert updated.json()["installation_id"] == str(installation_id)
    assert updated.json()["exit_notification_enabled"] is False
    assert updated.json()["last_train_risk_notification_enabled"] is True
    assert updated.json()["advance_minutes"] == 20
    assert updated.json()["created_at"] == first.json()["created_at"]


def test_notification_preference_supports_all_ui_advance_options(
    client: TestClient,
) -> None:
    for advance_minutes in (5, 10, 20):
        response = client.put(
            f"/api/v1/notification-preferences/{uuid4()}",
            json=_settings(advance_minutes=advance_minutes),
        )

        assert response.status_code == 200
        assert response.json()["advance_minutes"] == advance_minutes


def test_notification_preference_rejects_unsupported_advance_minutes(
    client: TestClient,
) -> None:
    response = client.put(
        f"/api/v1/notification-preferences/{uuid4()}",
        json=_settings(advance_minutes=30),
    )

    assert response.status_code == 422


def test_notification_preference_allows_both_alerts_to_be_disabled(
    client: TestClient,
) -> None:
    response = client.put(
        f"/api/v1/notification-preferences/{uuid4()}",
        json=_settings(exit_enabled=False, last_train_risk_enabled=False),
    )

    assert response.status_code == 200
    assert response.json()["exit_notification_enabled"] is False
    assert response.json()["last_train_risk_notification_enabled"] is False


def test_notification_preference_rejects_removed_concert_end_field(
    client: TestClient,
) -> None:
    response = client.put(
        f"/api/v1/notification-preferences/{uuid4()}",
        json={"concert_end_notification_enabled": False},
    )

    assert response.status_code == 422


def test_notification_preference_not_found(client: TestClient) -> None:
    installation_id = uuid4()
    response = client.get(
        f"/api/v1/notification-preferences/{installation_id}"
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": "NOTIFICATION_PREFERENCE_NOT_FOUND",
        "message": "저장된 알림 설정을 찾을 수 없습니다.",
        "details": {"installation_id": str(installation_id)},
    }


def test_notification_preference_requires_uuid(client: TestClient) -> None:
    response = client.get(
        "/api/v1/notification-preferences/not-a-valid-uuid"
    )

    assert response.status_code == 422


def test_notification_preference_returns_canonical_uuid(
    client: TestClient,
) -> None:
    installation_id = UUID("F47AC10B-58CC-4372-A567-0E02B2C3D479")
    response = client.put(
        f"/api/v1/notification-preferences/{str(installation_id).upper()}",
        json=_settings(),
    )

    assert response.status_code == 200
    assert response.json()["installation_id"] == str(installation_id)
