from collections.abc import Generator
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routes.performances import get_kopis_client, get_service_date
from app.clients.kopis import KopisClient
from app.core.config import Settings, get_settings
from app.main import app
from app.models import DataSourceRecord, Performance, Venue

IMPORT_HEADERS = {"X-KOPIS-Import-Key": "test-import-key"}


@pytest.fixture(autouse=True)
def fixed_service_date() -> Generator[None, None, None]:
    app.dependency_overrides[get_service_date] = lambda: date(2026, 12, 1)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        kopis_import_api_key="test-import-key",
    )
    yield
    app.dependency_overrides.pop(get_service_date, None)
    app.dependency_overrides.pop(get_settings, None)


SEARCH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dbs>
  <db>
    <mt20id>PF123456</mt20id>
    <prfnm>샘플 아이돌 월드 투어</prfnm>
    <prfpdfrom>2026.12.10</prfpdfrom>
    <prfpdto>2026.12.11</prfpdto>
    <fcltynm>샘플 아레나</fcltynm>
    <poster>https://example.com/poster.jpg</poster>
    <genrenm>대중음악</genrenm>
    <prfstate>공연중</prfstate>
  </db>
</dbs>
"""

PERFORMANCE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dbs>
  <db>
    <mt20id>PF123456</mt20id>
    <prfnm>샘플 아이돌 월드 투어</prfnm>
    <prfpdfrom>2026.12.10</prfpdfrom>
    <prfpdto>2026.12.11</prfpdto>
    <fcltynm>샘플 아레나</fcltynm>
    <prfcast>샘플 아이돌</prfcast>
    <prfruntime>2시간 30분</prfruntime>
    <genrenm>대중음악</genrenm>
    <prfstate>공연예정</prfstate>
    <mt10id>FC123456</mt10id>
    <dtguidance>목요일(19:00), 금요일(18:00)</dtguidance>
  </db>
</dbs>
"""

VENUE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dbs>
  <db>
    <mt10id>FC123456</mt10id>
    <fcltynm>샘플 아레나</fcltynm>
    <adres>서울특별시 샘플구 샘플로 1</adres>
    <la>37.5678</la>
    <lo>127.1234</lo>
  </db>
</dbs>
"""


def _artist_candidates_xml() -> bytes:
    items = []
    for kopis_id, name in (
        ("PF-IVE", "아이브 콘서트"),
        ("PF-OTHER", "다른 가수 콘서트"),
        ("PF-FUTURE", "아이브 예정 공연"),
    ):
        items.append(
            f"""<db><mt20id>{kopis_id}</mt20id><prfnm>{name}</prfnm>
            <prfpdfrom>2026.12.01</prfpdfrom>
            <prfpdto>2026.12.31</prfpdto><fcltynm>샘플 공연장</fcltynm>
            <genrenm>대중음악</genrenm><prfstate>공연중</prfstate></db>"""
        )
    return f"<dbs>{''.join(items)}</dbs>".encode()


def _artist_detail_xml(
    kopis_id: str,
    *,
    cast: str,
    performance_status: str = "공연중",
) -> bytes:
    return f"""<dbs><db><mt20id>{kopis_id}</mt20id>
    <prfnm>아티스트 검색 공연</prfnm>
    <prfpdfrom>2026.12.01</prfpdfrom><prfpdto>2026.12.31</prfpdto>
    <fcltynm>샘플 공연장</fcltynm><prfcast>{cast}</prfcast>
    <prfruntime>120분</prfruntime><genrenm>대중음악</genrenm>
    <prfstate>{performance_status}</prfstate><mt10id>FC123456</mt10id>
    </db></dbs>""".encode()


def _mock_client(
    handler: httpx.MockTransport,
    *,
    api_key: str = "test-key",
    cache_ttl_seconds: float = 1800.0,
) -> KopisClient:
    return KopisClient(
        api_key=api_key,
        detail_cache_ttl_seconds=cache_ttl_seconds,
        transport=handler,
    )


def _kopis_transport(request: httpx.Request) -> httpx.Response:
    assert request.url.params["service"] == "test-key"
    if request.url.path.endswith("/pblprfr"):
        return httpx.Response(200, content=SEARCH_XML.encode())
    if request.url.path.endswith("/pblprfr/PF123456"):
        return httpx.Response(200, content=PERFORMANCE_XML.encode())
    if request.url.path.endswith("/prfplc/FC123456"):
        return httpx.Response(200, content=VENUE_XML.encode())
    raise AssertionError(f"unexpected KOPIS path: {request.url.path}")


def test_search_kopis_performances_returns_normalized_items(
    client: TestClient,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["stdate"] == "20261201"
        assert request.url.params["eddate"] == "20261230"
        assert request.url.params["cpage"] == "1"
        assert request.url.params["rows"] == "100"
        assert "shprfnm" not in request.url.params
        assert request.url.params["prfstate"] == "02"
        return _kopis_transport(request)

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": " 샘플 아이돌 ",
            "page": 1,
            "size": 5,
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "kopis_id": "PF123456",
                "concert_name": "샘플 아이돌 월드 투어",
                "start_date": "2026-12-10",
                "end_date": "2026-12-11",
                "venue_name": "샘플 아레나",
                "genre": "대중음악",
                "status": "공연중",
                "poster_url": "https://example.com/poster.jpg",
            }
        ],
        "meta": {
            "date_from": "2026-12-01",
            "date_to": "2026-12-30",
            "page": 1,
            "size": 5,
            "has_next": False,
            "search_by": "performance",
            "scanned_count": 1,
            "partial": False,
        },
    }


@pytest.mark.parametrize(
    ("query", "concert_name"),
    [
        ("world tour", "IVE WORLD TOUR IN SEOUL"),
        ("월드", "샘플 아이돌 월드 투어"),
    ],
)
def test_performance_search_supports_partial_and_case_insensitive_queries(
    client: TestClient,
    query: str,
    concert_name: str,
) -> None:
    search_xml = SEARCH_XML.replace("샘플 아이돌 월드 투어", concert_name)

    def handler(request: httpx.Request) -> httpx.Response:
        assert "shprfnm" not in request.url.params
        return httpx.Response(200, content=search_xml.encode())

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get(
        "/api/v1/performances/search",
        params={"query": query, "search_by": "performance"},
    )

    assert response.status_code == 200
    assert response.json()["items"][0]["concert_name"] == concert_name


def test_performance_search_preserves_overflow_matches_for_next_page(
    client: TestClient,
) -> None:
    items = "".join(
        f"""<db><mt20id>PF-{index:02d}</mt20id>
        <prfnm>IVE WORLD TOUR {index:02d}</prfnm>
        <prfpdfrom>2026.12.01</prfpdfrom>
        <prfpdto>2026.12.31</prfpdto>
        <fcltynm>샘플 공연장</fcltynm>
        <genrenm>대중음악</genrenm><prfstate>공연중</prfstate></db>"""
        for index in range(30)
    )
    response_xml = f"<dbs>{items}</dbs>".encode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["cpage"] == "1"
        assert request.url.params["rows"] == "100"
        return httpx.Response(200, content=response_xml)

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client
    params = {
        "query": "world tour",
        "search_by": "performance",
        "size": 20,
    }

    first = client.get(
        "/api/v1/performances/search",
        params={**params, "page": 1},
    )
    second = client.get(
        "/api/v1/performances/search",
        params={**params, "page": 2},
    )

    assert [item["kopis_id"] for item in first.json()["items"]] == [
        f"PF-{index:02d}" for index in range(20)
    ]
    assert [item["kopis_id"] for item in second.json()["items"]] == [
        f"PF-{index:02d}" for index in range(20, 30)
    ]
    assert first.json()["meta"]["has_next"] is True
    assert second.json()["meta"]["has_next"] is False
    assert first.json()["meta"]["partial"] is False
    assert second.json()["meta"]["partial"] is False


def test_search_kopis_performances_supports_upcoming_status(
    client: TestClient,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["prfstate"] == "01"
        return httpx.Response(
            200,
            content=SEARCH_XML.replace("공연중", "공연예정").encode(),
        )

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get(
        "/api/v1/performances/search",
        params={"query": "샘플 아이돌", "status": "upcoming"},
    )

    assert response.status_code == 200
    assert response.json()["items"][0]["status"] == "공연예정"
    assert response.json()["meta"]["status"] == "upcoming"


def test_get_upcoming_performances_returns_nearest_scheduled_concerts(
    client: TestClient,
) -> None:
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        assert request.url.params["stdate"] == "20261201"
        assert request.url.params["eddate"] == "20261230"
        assert request.url.params["cpage"] == "1"
        assert request.url.params["rows"] == "100"
        assert request.url.params["shcate"] == "CCCD"
        assert request.url.params["prfstate"] == "01"
        assert "shprfnm" not in request.url.params
        return httpx.Response(200, content=UPCOMING_XML.encode())

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get(
        "/api/v1/performances/upcoming",
        params={"limit": 3},
    )
    cached_response = client.get(
        "/api/v1/performances/upcoming",
        params={"limit": 5},
    )

    assert response.status_code == 200
    assert cached_response.status_code == 200
    assert request_count == 1
    body = response.json()
    assert [item["kopis_id"] for item in body["items"]] == [
        "PF-SOON",
        "PF-LATER",
    ]
    assert body["meta"] == {
        "date_from": "2026-12-01",
        "date_to": "2026-12-30",
        "limit": 3,
        "source": "kopis",
    }


def test_get_upcoming_performance_detail_returns_dates_and_sessions(
    client: TestClient,
) -> None:
    kopis_client = _mock_client(httpx.MockTransport(_kopis_transport))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get("/api/v1/performances/kopis/PF123456")

    assert response.status_code == 200
    body = response.json()
    assert body["kopis_id"] == "PF123456"
    assert body["artist_names"] == ["샘플 아이돌"]
    assert body["runtime_min"] == 150
    assert body["schedule_text"] == "목요일(19:00), 금요일(18:00)"
    assert body["poster_url"] == "https://example.com/detail-poster.jpg"
    assert body["available_dates"] == [
        {
            "performance_date": "2026-12-10",
            "sessions": [
                {
                    "sequence": 1,
                    "scheduled_start_at": "2026-12-10T19:00:00+09:00",
                }
            ],
        },
        {
            "performance_date": "2026-12-11",
            "sessions": [
                {
                    "sequence": 1,
                    "scheduled_start_at": "2026-12-11T18:00:00+09:00",
                }
            ],
        },
    ]


def test_get_performance_detail_includes_date_with_unknown_start_time(
    client: TestClient,
) -> None:
    detail_xml = PERFORMANCE_XML.replace(
        "목요일(19:00), 금요일(18:00)",
        "목요일(19:00)",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/pblprfr/PF123456")
        return httpx.Response(200, content=detail_xml.encode())

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client

    response = client.get("/api/v1/performances/kopis/PF123456")

    assert response.status_code == 200
    assert response.json()["available_dates"][1] == {
        "performance_date": "2026-12-11",
        "sessions": [
            {
                "sequence": 1,
                "scheduled_start_at": None,
            }
        ],
    }


@pytest.mark.parametrize(
    ("query", "cast"),
    [
        ("플네임", "더 플네임 밴드"),
        ("iV", "IVE"),
    ],
)
def test_artist_match_supports_partial_and_case_insensitive_queries(
    query: str,
    cast: str,
) -> None:
    normalized_query = KopisClient._normalize_artist_name(query)

    assert KopisClient._cast_matches_artist(cast, {normalized_query})


@pytest.mark.parametrize("limit", [2, 6])
def test_get_upcoming_performances_rejects_limit_outside_home_range(
    client: TestClient,
    limit: int,
) -> None:
    response = client.get(
        "/api/v1/performances/upcoming",
        params={"limit": limit},
    )

    assert response.status_code == 422


def test_search_kopis_performances_by_artist_uses_aliases_and_detail_cache(
    client: TestClient,
) -> None:
    request_counts = {"list": 0, "detail": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pblprfr"):
            request_counts["list"] += 1
            assert request.url.params["rows"] == "3"
            assert request.url.params["shcate"] == "CCCD"
            assert request.url.params["prfstate"] == "02"
            assert "shprfnm" not in request.url.params
            return httpx.Response(200, content=_artist_candidates_xml())

        request_counts["detail"] += 1
        if request.url.path.endswith("/PF-IVE"):
            return httpx.Response(
                200,
                content=_artist_detail_xml("PF-IVE", cast="IVE"),
            )
        if request.url.path.endswith("/PF-OTHER"):
            return httpx.Response(
                200,
                content=_artist_detail_xml("PF-OTHER", cast="다른 가수"),
            )
        if request.url.path.endswith("/PF-FUTURE"):
            return httpx.Response(
                200,
                content=_artist_detail_xml(
                    "PF-FUTURE",
                    cast="아이브",
                    performance_status="공연예정",
                ),
            )
        raise AssertionError(f"unexpected KOPIS path: {request.url.path}")

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        kopis_artist_search_candidate_limit=3,
        kopis_artist_aliases={"아이브": ["IVE"]},
    )
    params = {
        "query": "아이브",
        "search_by": "artist",
    }

    first = client.get("/api/v1/performances/search", params=params)
    second = client.get("/api/v1/performances/search", params=params)

    assert first.status_code == 200
    assert second.status_code == 200
    assert [item["kopis_id"] for item in second.json()["items"]] == ["PF-IVE"]
    assert second.json()["meta"] == {
        "date_from": "2026-12-01",
        "date_to": "2026-12-30",
        "page": 1,
        "size": 20,
        "has_next": True,
        "search_by": "artist",
        "scanned_count": 3,
        "partial": True,
    }
    assert request_counts == {"list": 2, "detail": 3}


def test_artist_search_preserves_matches_when_size_is_below_candidate_limit(
    client: TestClient,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pblprfr"):
            assert request.url.params["rows"] == "1"
            page = int(request.url.params["cpage"])
            kopis_id = f"PF-PAGE-{page}"
            content = f"""<dbs><db><mt20id>{kopis_id}</mt20id>
            <prfnm>아이브 공연 {page}</prfnm>
            <prfpdfrom>2026.12.01</prfpdfrom>
            <prfpdto>2026.12.31</prfpdto><fcltynm>샘플 공연장</fcltynm>
            <genrenm>대중음악</genrenm><prfstate>공연중</prfstate>
            </db></dbs>""".encode()
            return httpx.Response(200, content=content)

        kopis_id = request.url.path.rsplit("/", maxsplit=1)[-1]
        return httpx.Response(
            200,
            content=_artist_detail_xml(kopis_id, cast="IVE"),
        )

    kopis_client = _mock_client(httpx.MockTransport(handler))
    app.dependency_overrides[get_kopis_client] = lambda: kopis_client
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        kopis_import_api_key="test-import-key",
        kopis_artist_search_candidate_limit=3,
        kopis_artist_aliases={"아이브": ["IVE"]},
    )

    responses = [
        client.get(
            "/api/v1/performances/search",
            params={
                "query": "아이브",
                "search_by": "artist",
                "page": page,
                "size": 1,
            },
        )
        for page in (1, 2, 3)
    ]

    assert all(response.status_code == 200 for response in responses)
    assert [
        response.json()["items"][0]["kopis_id"] for response in responses
    ] == ["PF-PAGE-1", "PF-PAGE-2", "PF-PAGE-3"]
    assert all(response.json()["meta"]["has_next"] for response in responses)
    assert all(
        response.json()["meta"]["scanned_count"] == 1
        for response in responses
    )


def test_search_kopis_performances_hides_date_query_parameters() -> None:
    parameters = app.openapi()["paths"]["/api/v1/performances/search"]["get"][
        "parameters"
    ]
    parameter_names = {parameter["name"] for parameter in parameters}

    assert "date_from" not in parameter_names
    assert "date_to" not in parameter_names


def test_search_kopis_performances_rejects_whitespace_query(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "   ",
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_PERFORMANCE_QUERY"


def test_search_kopis_performances_requires_api_key(client: TestClient) -> None:
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(
        httpx.MockTransport(_kopis_transport), api_key=""
    )

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "샘플 아이돌",
        },
    )

    assert response.status_code == 503
    assert response.json()["code"] == "KOPIS_API_NOT_CONFIGURED"


def test_search_kopis_performances_handles_timeout(client: TestClient) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(
        httpx.MockTransport(handler)
    )

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "샘플 아이돌",
        },
    )

    assert response.status_code == 504
    assert response.json()["code"] == "KOPIS_API_TIMEOUT"


def test_search_kopis_performances_rejects_malformed_xml(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"not-xml")
    )
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(transport)

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "샘플 아이돌",
        },
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KOPIS_API_INVALID_RESPONSE"


def test_search_kopis_performances_returns_empty_items(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=b"<dbs />")
    )
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(transport)

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "없는 공연",
        },
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["meta"]["has_next"] is False


def test_search_kopis_performances_converts_upstream_error(
    client: TestClient,
) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(transport)

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "샘플 아이돌",
        },
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KOPIS_API_ERROR"
    assert response.json()["details"]["upstream_status"] == 500


def test_search_kopis_performances_converts_xml_service_error(
    client: TestClient,
) -> None:
    error_xml = b"""<OpenAPI_ServiceResponse><cmmMsgHeader>
    <errMsg>SERVICE ERROR</errMsg><returnReasonCode>20</returnReasonCode>
    </cmmMsgHeader></OpenAPI_ServiceResponse>"""
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=error_xml)
    )
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(transport)

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "샘플 아이돌",
        },
    )

    assert response.status_code == 502
    assert response.json()["code"] == "KOPIS_API_ERROR"
    assert response.json()["details"]["upstream_code"] == "20"


def test_search_kopis_performances_converts_no_data_code_to_empty_items(
    client: TestClient,
) -> None:
    no_data_xml = b"""<OpenAPI_ServiceResponse><cmmMsgHeader>
    <errMsg>NODATA ERROR</errMsg><returnReasonCode>04</returnReasonCode>
    </cmmMsgHeader></OpenAPI_ServiceResponse>"""
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, content=no_data_xml)
    )
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(transport)

    response = client.get(
        "/api/v1/performances/search",
        params={
            "query": "없는 공연",
        },
    )

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_import_kopis_performance_is_idempotent(
    client: TestClient,
    db_session: Session,
) -> None:
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(
        httpx.MockTransport(_kopis_transport)
    )
    payload = {
        "kopis_id": "PF123456",
        "artist_name": "샘플 아이돌",
        "scheduled_start_at": "2026-12-10T19:00:00+09:00",
        "show_sequence": 1,
    }

    first = client.post(
        "/api/v1/performances/import",
        json=payload,
        headers=IMPORT_HEADERS,
    )
    second = client.post(
        "/api/v1/performances/import",
        json=payload,
        headers=IMPORT_HEADERS,
    )

    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["concert_name"] == "샘플 아이돌 월드 투어"
    assert second.json()["official_runtime_min"] == 150
    assert second.json()["performance_type"] == "concert"
    assert second.json()["status"] == "scheduled"
    assert second.json()["venue"]["kopis_venue_id"] == "FC123456"
    assert second.json()["venue"]["location"] == {
        "latitude": 37.5678,
        "longitude": 127.1234,
    }

    assert db_session.scalar(select(func.count()).select_from(Performance)) == 1
    assert db_session.scalar(select(func.count()).select_from(Venue)) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(DataSourceRecord)) == 2
    )
    source_types = set(db_session.scalars(select(DataSourceRecord.resource_type)))
    assert source_types == {"performance", "venue"}


def test_import_kopis_performance_requires_operator_key(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/v1/performances/import",
        json={
            "kopis_id": "PF123456",
            "artist_name": "샘플 아이돌",
            "scheduled_start_at": "2026-12-10T19:00:00+09:00",
        },
    )

    assert response.status_code == 401
    assert response.json()["code"] == "KOPIS_IMPORT_UNAUTHORIZED"


def test_import_kopis_performance_requires_server_auth_configuration(
    client: TestClient,
) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        kopis_import_api_key="",
    )

    response = client.post(
        "/api/v1/performances/import",
        json={
            "kopis_id": "PF123456",
            "artist_name": "샘플 아이돌",
            "scheduled_start_at": "2026-12-10T19:00:00+09:00",
        },
        headers=IMPORT_HEADERS,
    )

    assert response.status_code == 503
    assert response.json()["code"] == "KOPIS_IMPORT_AUTH_NOT_CONFIGURED"


def test_import_kopis_performance_rejects_session_outside_period(
    client: TestClient,
    db_session: Session,
) -> None:
    app.dependency_overrides[get_kopis_client] = lambda: _mock_client(
        httpx.MockTransport(_kopis_transport)
    )

    response = client.post(
        "/api/v1/performances/import",
        json={
            "kopis_id": "PF123456",
            "artist_name": "샘플 아이돌",
            "scheduled_start_at": "2026-12-12T19:00:00+09:00",
        },
        headers=IMPORT_HEADERS,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_PERFORMANCE_SESSION"
    assert db_session.scalar(select(func.count()).select_from(Performance)) == 0
    assert db_session.scalar(select(func.count()).select_from(Venue)) == 0


def test_import_kopis_performance_requires_timezone(client: TestClient) -> None:
    response = client.post(
        "/api/v1/performances/import",
        json={
            "kopis_id": "PF123456",
            "artist_name": "샘플 아이돌",
            "scheduled_start_at": "2026-12-10T19:00:00",
        },
        headers=IMPORT_HEADERS,
    )

    assert response.status_code == 422
