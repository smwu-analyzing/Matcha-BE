from uuid import uuid4

from fastapi.testclient import TestClient


def test_register_and_read_push_installation(client: TestClient) -> None:
    installation_id = uuid4()
    path = f"/api/v1/push-installations/{installation_id}"

    registered = client.put(path, json={"fid": "firebase-installation-id-1"})

    assert registered.status_code == 200
    assert registered.json()["installation_id"] == str(installation_id)
    assert registered.json()["active"] is True
    assert "fid" not in registered.json()

    loaded = client.get(path)
    assert loaded.status_code == 200
    assert loaded.json() == registered.json()


def test_register_push_installation_updates_fid_without_exposing_it(
    client: TestClient,
) -> None:
    installation_id = uuid4()
    path = f"/api/v1/push-installations/{installation_id}"
    client.put(path, json={"fid": "firebase-installation-id-old"})

    updated = client.put(path, json={"fid": "firebase-installation-id-new"})

    assert updated.status_code == 200
    assert updated.json()["active"] is True
    assert "fid" not in updated.json()


def test_register_push_installation_rejects_duplicate_fid(
    client: TestClient,
) -> None:
    fid = "firebase-installation-id-shared"
    first = client.put(
        f"/api/v1/push-installations/{uuid4()}", json={"fid": fid}
    )
    second = client.put(
        f"/api/v1/push-installations/{uuid4()}", json={"fid": fid}
    )

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["code"] == "FCM_FID_ALREADY_REGISTERED"
    assert fid not in str(second.json())


def test_unregister_push_installation(client: TestClient) -> None:
    installation_id = uuid4()
    path = f"/api/v1/push-installations/{installation_id}"
    client.put(path, json={"fid": "firebase-installation-id-delete"})

    deleted = client.delete(path)

    assert deleted.status_code == 204
    assert deleted.content == b""
    loaded = client.get(path)
    assert loaded.status_code == 200
    assert loaded.json()["active"] is False

    repeated = client.delete(path)
    assert repeated.status_code == 404


def test_register_push_installation_rejects_invalid_fid(
    client: TestClient,
) -> None:
    response = client.put(
        f"/api/v1/push-installations/{uuid4()}",
        json={"fid": "invalid fid with spaces"},
    )

    assert response.status_code == 422
