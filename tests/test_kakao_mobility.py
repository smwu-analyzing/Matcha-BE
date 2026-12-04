from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.clients.kakao_mobility import KakaoMobilityClient


@pytest.mark.anyio
async def test_future_route_uses_ai_exit_time_and_normalizes_geometry():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        seen["authorization"] = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "routes": [
                    {
                        "result_code": 0,
                        "result_msg": "길찾기 성공",
                        "summary": {
                            "distance": 12500,
                            "duration": 1800,
                            "fare": {"taxi": 16000, "toll": 0},
                        },
                        "sections": [
                            {"roads": [{"vertexes": [126.9, 37.5, 127.0, 37.6]}]}
                        ],
                    }
                ]
            },
        )

    client = KakaoMobilityClient(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    departure = datetime(2026, 12, 10, 22, 30, tzinfo=ZoneInfo("Asia/Seoul"))
    result = await client.get_future_route(
        origin_latitude=37.5,
        origin_longitude=126.9,
        origin_name="공연장",
        destination_latitude=37.6,
        destination_longitude=127.0,
        destination_name="목적지",
        departure_at=departure,
    )

    assert seen["authorization"] == "KakaoAK test-key"
    assert seen["url"].path == "/v1/future/directions"
    assert seen["url"].params["departure_time"] == "202612102230"
    assert result.summary.distance_m == 12500
    assert result.summary.duration_sec == 1800
    assert result.arrival_estimate_at.hour == 23
    assert result.route_points == [[37.5, 126.9], [37.6, 127.0]]
