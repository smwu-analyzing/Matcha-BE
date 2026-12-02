import httpx
from fastapi.testclient import TestClient

from app.api.routes.places import get_kakao_place_client
from app.clients.kakao_places import KakaoPlaceClient
from app.main import app


def _kakao_payload(*, documents: list[dict[str, str]]) -> dict[str, object]:
    return {
        "documents": documents,
        "meta": {
            "total_count": len(documents),
            "pageable_count": len(documents),
            "is_end": True,
        },
    }


def _place_document() -> dict[str, str]:
    return {
        "id": "12345",
        "place_name": "서울역",
        "category_name": "교통,수송 > 기차,철도 > 기차역",
        "phone": "1544-7788",
        "address_name": "서울 용산구 동자동 43-205",
        "road_address_name": "서울 용산구 한강대로 405",
        "x": "126.970663",
        "y": "37.554648",
        "place_url": "http://place.map.kakao.com/12345",
    }


def _client_with_transport(
    handler: httpx.MockTransport,
) -> KakaoPlaceClient:
    return KakaoPlaceClient(
        api_key="test-rest-api-key",
        transport=handler,
    )


def test_search_places_returns_normalized_candidates(client: TestClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "KakaoAK test-rest-api-key"
        assert request.url.params["query"] == "서울역"
        assert request.url.params["page"] == "2"
        assert request.url.params["size"] == "5"
        return httpx.Response(
            200,
            json=_kakao_payload(documents=[_place_document()]),
        )

    kakao_client = _client_with_transport(httpx.MockTransport(handler))
    app.dependency_overrides[get_kakao_place_client] = lambda: kakao_client

    response = client.get(
        "/api/v1/places/search",
        params={"query": " 서울역 ", "page": 2, "size": 5},
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "id": "12345",
                "name": "서울역",
                "category_name": "교통,수송 > 기차,철도 > 기차역",
                "phone": "1544-7788",
                "address": "서울 용산구 동자동 43-205",
                "road_address": "서울 용산구 한강대로 405",
                "location": {
                    "latitude": 37.554648,
                    "longitude": 126.970663,
                },
                "place_url": "http://place.map.kakao.com/12345",
            }
        ],
        "meta": {
            "total_count": 1,
            "pageable_count": 1,
            "is_end": True,
            "page": 2,
            "size": 5,
        },
    }


def test_search_places_returns_empty_items(client: TestClient) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, json=_kakao_payload(documents=[]))
    )
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "없는 장소"},
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["meta"]["total_count"] == 0


def test_search_places_distinguishes_quota_error(client: TestClient) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(429))
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 429
    assert response.json()["code"] == "KAKAO_API_QUOTA_EXCEEDED"
    assert response.json()["details"]["upstream_status"] == 429


def test_search_places_recognizes_kakao_quota_error_code(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            400,
            json={"code": -10, "msg": "API limit has been exceeded."},
        )
    )
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 429
    assert response.json()["code"] == "KAKAO_API_QUOTA_EXCEEDED"
    assert response.json()["details"]["upstream_status"] == 400


def test_search_places_keeps_non_quota_bad_request_generic(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(400, json={"code": -2, "msg": "Bad parameter"})
    )
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KAKAO_API_ERROR"


def test_search_places_keeps_malformed_bad_request_generic(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(400, content=b"not-json")
    )
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KAKAO_API_ERROR"


def test_search_places_converts_external_error(client: TestClient) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    app.dependency_overrides[get_kakao_place_client] = lambda: (
        _client_with_transport(transport)
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KAKAO_API_ERROR"
    assert response.json()["details"]["upstream_status"] == 500


def test_search_places_distinguishes_timeout(client: TestClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    kakao_client = _client_with_transport(httpx.MockTransport(handler))
    app.dependency_overrides[get_kakao_place_client] = lambda: kakao_client

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 504
    assert response.json()["code"] == "KAKAO_API_TIMEOUT"


def test_search_places_rejects_whitespace_query(client: TestClient) -> None:
    response = client.get(
        "/api/v1/places/search",
        params={"query": "   "},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_PLACE_QUERY"


def test_search_places_requires_api_key(client: TestClient) -> None:
    app.dependency_overrides[get_kakao_place_client] = lambda: KakaoPlaceClient(
        api_key=""
    )

    response = client.get(
        "/api/v1/places/search",
        params={"query": "서울역"},
    )

    assert response.status_code == 503
    assert response.json()["code"] == "KAKAO_API_NOT_CONFIGURED"
