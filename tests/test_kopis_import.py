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
