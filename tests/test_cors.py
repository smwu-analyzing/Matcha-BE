from fastapi.testclient import TestClient

import app.main as main_module
from app.core.config import Settings


def test_cors_allows_configured_frontend(monkeypatch) -> None:
    settings = Settings(
        cors_allowed_origins=(
            "http://localhost:5173, https://smwu-matcha.vercel.app/"
        )
    )
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)

    with TestClient(main_module.create_app()) as test_client:
        response = test_client.options(
            "/api/v1/health",
            headers={
                "Origin": "https://smwu-matcha.vercel.app",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert (
        response.headers["access-control-allow-origin"]
        == "https://smwu-matcha.vercel.app"
    )


def test_cors_does_not_allow_unknown_frontend(monkeypatch) -> None:
    settings = Settings(
        cors_allowed_origins="https://smwu-matcha.vercel.app"
    )
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)

    with TestClient(main_module.create_app()) as test_client:
        response = test_client.options(
            "/api/v1/health",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_cors_origin_parser_removes_blanks_slashes_and_duplicates() -> None:
    settings = Settings(
        cors_allowed_origins=(
            " https://smwu-matcha.vercel.app/, ,"
            "https://smwu-matcha.vercel.app"
        )
    )

    assert settings.get_cors_allowed_origins() == [
        "https://smwu-matcha.vercel.app"
    ]
