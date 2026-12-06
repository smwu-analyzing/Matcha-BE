import httpx
from fastapi.testclient import TestClient

from app.api.routes.transit import get_kakao_transit_client
from app.clients.kakao_transit import KakaoTransitClient
from app.main import app


def _transit_payload() -> dict[str, object]:
    return {
        "status": "OK",
        "properties": {
            "total": 1,
            "bus": 0,
            "subway": 1,
            "busAndSubway": 0,
            "landingURL": "https://map.kakao.com/link/by/traffic/example",
        },
        "routes": [
            {
                "properties": {
                    "type": "SUBWAY",
                    "totalDistance": 12500,
                    "totalTime": 2100,
                    "transfers": 1,
                    "fare": {"value": 1650, "min": 1550, "max": 1750},
                },
                "steps": [
                    {
                        "properties": {
                            "guidance": "공연장에서 역까지 도보 이동",
                            "type": "WALKING",
                            "distance": 350,
                            "time": 300,
                            "stops": [],
                            "vehicles": [],
                        },
                        "path": {
                            "points": [
                                [127.1, 37.5],
                                [127.1, 37.5],
                                [127.11, 37.51],
                            ]
                        },
                    },
                    {
                        "properties": {
                            "guidance": "2호선 강남역에서 시청역까지 이동",
                            "type": "SUBWAY",
                            "distance": 12150,
                            "time": 1800,
                            "stops": [{"name": "강남역"}, {"name": "시청역"}],
                            "vehicles": [{"name": "2호선", "type": "일반"}],
                        },
                        "path": {"points": [[127.11, 37.51], [126.98, 37.56]]},
                    },
                ],
            }
        ],
    }


def _client_with_transport(transport: httpx.AsyncBaseTransport) -> KakaoTransitClient:
    return KakaoTransitClient(api_key="test-rest-api-key", transport=transport)


def _request_params() -> dict[str, object]:
    return {
        "origin_latitude": 37.5,
        "origin_longitude": 127.1,
        "origin_name": " 공연장 ",
        "destination_latitude": 37.56,
        "destination_longitude": 126.98,
        "destination_name": " 서울시청 ",
    }


def test_public_transit_routes_returns_normalized_candidates(
    client: TestClient,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/routing/publictraffic"
        assert request.headers["Authorization"] == "KakaoAK test-rest-api-key"
        assert request.url.params["start_x"] == "127.1"
        assert request.url.params["start_y"] == "37.5"
        assert request.url.params["s_name"] == "공연장"
        assert request.url.params["end_x"] == "126.98"
        assert request.url.params["end_y"] == "37.56"
        assert request.url.params["e_name"] == "서울시청"
        assert request.url.params["input_coord"] == "WGS84"
        assert request.url.params["output_coord"] == "WGS84"
        return httpx.Response(200, json=_transit_payload())

    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(httpx.MockTransport(handler))
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 200
    payload = response.json()
    assert payload["provider"] == "kakao_map"
    assert payload["origin"] == {
        "name": "공연장",
        "latitude": 37.5,
        "longitude": 127.1,
    }
    assert payload["destination"]["name"] == "서울시청"
    assert payload["counts"] == {
        "total": 1,
        "bus": 0,
        "subway": 1,
        "bus_and_subway": 0,
    }
    assert payload["routes"][0]["mode"] == "subway"
    assert payload["routes"][0]["fare"] == {
        "value": 1650,
        "minimum": 1550,
        "maximum": 1750,
    }
    assert payload["routes"][0]["steps"][0]["route_points"] == [
        [37.5, 127.1],
        [37.51, 127.11],
    ]
    assert payload["routes"][0]["steps"][1]["stops"] == [
        {"name": "강남역"},
        {"name": "시청역"},
    ]
    assert payload["timetable_validated"] is False
    assert "막차" in payload["note"]


def test_public_transit_routes_converts_no_results(client: TestClient) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"status": "NO_RESULTS"})
    )
    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 422
    assert response.json()["code"] == "TRANSIT_ROUTE_NOT_FOUND"
    assert response.json()["details"]["provider_status"] == "NO_RESULTS"


def test_public_transit_routes_rejects_equal_points_without_provider_call(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/v1/routes/public-transit",
        params={
            **_request_params(),
            "destination_latitude": 37.5,
            "destination_longitude": 127.1,
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "TRANSIT_ROUTE_INVALID_REQUEST"


def test_public_transit_routes_rejects_whitespace_name(client: TestClient) -> None:
    response = client.get(
        "/api/v1/routes/public-transit",
        params={**_request_params(), "destination_name": "   "},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_DESTINATION_NAME"


def test_public_transit_routes_distinguishes_quota_error(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            400,
            json={"code": -10, "msg": "API limit has been exceeded."},
        )
    )
    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 429
    assert response.json()["code"] == "KAKAO_TRANSIT_QUOTA_EXCEEDED"
    assert response.json()["details"]["upstream_status"] == 400


def test_public_transit_routes_converts_external_error(client: TestClient) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 502
    assert response.json()["code"] == "KAKAO_TRANSIT_API_ERROR"
    assert response.json()["details"]["upstream_status"] == 500


def test_public_transit_routes_distinguishes_timeout(client: TestClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(httpx.MockTransport(handler))
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 504
    assert response.json()["code"] == "KAKAO_TRANSIT_TIMEOUT"


def test_public_transit_routes_rejects_invalid_provider_response(
    client: TestClient,
) -> None:
    payload = _transit_payload()
    payload["routes"][0]["steps"][0]["path"]["points"] = [[181, 37.5]]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    app.dependency_overrides[get_kakao_transit_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 502
    assert response.json()["code"] == "KAKAO_TRANSIT_INVALID_RESPONSE"


def test_public_transit_routes_requires_api_key(client: TestClient) -> None:
    app.dependency_overrides[get_kakao_transit_client] = lambda: KakaoTransitClient(
        api_key=""
    )

    response = client.get("/api/v1/routes/public-transit", params=_request_params())

    assert response.status_code == 503
    assert response.json()["code"] == "KAKAO_TRANSIT_NOT_CONFIGURED"
