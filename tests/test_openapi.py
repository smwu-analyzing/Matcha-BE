from fastapi.testclient import TestClient


def test_openapi_documents_current_api_contract(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    document = response.json()
    assert "대중교통 경로" in document["info"]["description"]
    assert "미래 자동차 경로" in document["info"]["description"]
    assert [tag["name"] for tag in document["tags"]] == [
        "시스템",
        "상태",
        "공연",
        "공연장",
        "장소",
        "경로",
        "알림",
    ]

    paths = document["paths"]
    assert set(paths) == {
        "/",
        "/api/v1/health",
        "/api/v1/performances",
        "/api/v1/performances/upcoming",
        "/api/v1/performances/kopis/{kopis_id}",
        "/api/v1/performances/search",
        "/api/v1/performances/import",
        "/api/v1/performances/resolve",
        "/api/v1/performances/{performance_id}",
        "/api/v1/performances/{performance_id}/route",
        "/api/v1/performances/{performance_id}/notifications/exit",
        "/api/v1/performances/{performance_id}/notifications/exit/{installation_id}",
        "/api/v1/performances/{performance_id}/notifications/last-train-risk",
        "/api/v1/performances/{performance_id}/notifications/last-train-risk/{installation_id}",
        "/api/v1/venues/{venue_id}",
        "/api/v1/places/search",
        "/api/v1/routes/public-transit",
        "/api/v1/exit-recommendations",
        "/api/v1/notification-preferences/{installation_id}",
        "/api/v1/push-installations/{installation_id}",
    }

    import_operation = paths["/api/v1/performances/import"]["post"]
    assert import_operation["tags"] == ["공연"]
    assert set(import_operation["responses"]) >= {"200", "201", "401", "404"}
    assert (
        import_operation["responses"]["201"]["description"]
        == "새 공연 회차를 등록함"
    )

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

    for path_item in paths.values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            validation_response = operation.get("responses", {}).get("422")
            if validation_response is None:
                continue
            schema = validation_response["content"]["application/json"]["schema"]
            assert schema == {"$ref": "#/components/schemas/ErrorResponse"}


def test_openapi_describes_import_request_fields(client: TestClient) -> None:
    document = client.get("/openapi.json").json()
    schema = document["components"]["schemas"]["KopisPerformanceImportRequest"]

    assert schema["properties"]["kopis_id"]["description"] == "KOPIS 공연 식별자"
    assert "시간대 오프셋 필수" in schema["properties"]["scheduled_start_at"][
        "description"
    ]
