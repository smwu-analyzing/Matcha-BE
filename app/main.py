from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse

API_DESCRIPTION = """
Matcha 서비스의 공개 API입니다.

- 모든 서비스 API는 `/api/v1` 아래에 제공됩니다.
- 날짜와 시각은 ISO 8601 형식을 사용하며, 시각 입력에는 시간대 오프셋이 필요합니다.
- 아직 구현되지 않은 종료 시각 예측, 막차 경로 및 알림 예약·발송 API는 노출하지 않습니다.
""".strip()

OPENAPI_TAGS = [
    {"name": "시스템", "description": "API 기본 정보"},
    {"name": "상태", "description": "서비스와 데이터베이스 상태 확인"},
    {
        "name": "공연",
        "description": "내부 공연 회차 조회와 KOPIS 공연 검색·가져오기",
    },
    {"name": "공연장", "description": "등록된 공연장 상세 정보"},
    {"name": "장소", "description": "카카오 로컬 API 기반 귀가 목적지 검색"},
    {
        "name": "알림",
        "description": "브라우저 설치별 귀가 알림 설정과 FCM 설치 등록",
    },
]


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        debug=settings.debug,
    )

    cors_allowed_origins = settings.get_cors_allowed_origins()
    if cors_allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=cors_allowed_origins,
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @application.exception_handler(APIError)
    async def handle_api_error(_: Request, exc: APIError) -> JSONResponse:
        content = ErrorResponse(
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=content.model_dump(mode="json"),
        )

    @application.get(
        "/",
        tags=["시스템"],
        summary="API 기본 정보",
        description="현재 실행 중인 Matcha API의 이름을 반환합니다.",
        response_description="애플리케이션 이름",
    )
    def root() -> dict[str, str]:
        return {"message": settings.app_name}

    # Keep the original endpoint available while exposing versioned APIs.
    application.include_router(
        health_router,
        prefix="/health",
        include_in_schema=False,
    )
    application.include_router(api_router, prefix=settings.api_v1_prefix)
    return application


app = create_app()
