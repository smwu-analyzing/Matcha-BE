from fastapi.testclient import TestClient


def test_openapi_documents_current_api_contract(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    document = response.json()
    assert "아직 구현되지 않은" in document["info"]["description"]
    assert [tag["name"] for tag in document["tags"]] == [
        "시스템",
        "상태",
        "공연",
        "공연장",
        "장소",
        "알림",
    ]

    paths = document["paths"]
    assert set(paths) == {
        "/",
        "/api/v1/health",
        "/api/v1/performances/upcoming",
        "/api/v1/performances/kopis/{kopis_id}",
        "/api/v1/performances/search",
        "/api/v1/venues/{venue_id}",
        "/api/v1/places/search",
        "/api/v1/notification-preferences/{installation_id}",
        "/api/v1/push-installations/{installation_id}",
    }

    search_operation = paths["/api/v1/performances/search"]["get"]
    parameters = {item["name"]: item for item in search_operation["parameters"]}
    assert set(parameters) == {
        "query",
        "search_by",
        "status",
        "page",
        "size",
    }
    assert parameters["search_by"]["description"].startswith("검색 기준")
