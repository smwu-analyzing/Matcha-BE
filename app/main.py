
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse
from matcha_ai.inference import load_model

MODEL_PATH = Path(__file__).resolve().parents[1] / "matcha_model.joblib"
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    try:
        application.state.end_time_model = load_model(MODEL_PATH)
    except Exception:
        logger.exception("Failed to load end-time prediction model")
        application.state.end_time_model = None

    yield

    application.state.end_time_model = None


API_DESCRIPTION = """
Matcha 서비스의 공개 API입니다.

- 모든 서비스 API는 `/api/v1` 아래에 제공됩니다.
- 날짜와 시각은 ISO 8601 형식을 사용하며, 시각 입력에는 시간대 오프셋이 필요합니다.
- KOPIS 공연 가져오기 API는 운영자 전용입니다.
- 공연 회차 확정(POST /performances/resolve)을 통해 서버에서 AI 입력값을 자동으로 계산하고 저장합니다.
- 공연 상세 조회(GET /performances/{performance_id})에서 저장된 AI 입력값을 기반으로 종료·퇴장 예상 시각을 반환합니다. 별도의 AI 예측 API는 제공하지 않습니다.
- 확정된 회차의 AI 예상 퇴장 시각을 기준으로 설치별 FCM 퇴장 알림을 예약하거나 취소할 수 있습니다.
- ODsay 경로·막차 시간표와 AI 종료 예상을 비교해 개인별 막차 위험 알림을 예약하거나 취소할 수 있습니다.
- 카카오맵 API로 출발지와 목적지 좌표 기반 대중교통 경로 후보를 조회합니다.
- AI 퇴장 예상 시각 기반 미래 자동차 경로는 카카오모빌리티 API로 조회합니다.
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
    {"name": "경로", "description": "카카오맵 기반 대중교통 경로 후보와 미래 자동차 경로"},
    {
        "name": "알림",
        "description": "브라우저 설치별 귀가 알림 설정, 막차 위험 분석과 FCM 예약",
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
        lifespan=lifespan,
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

    @application.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "type": error["type"],
                "loc": list(error["loc"]),
                "msg": error["msg"],
            }
            for error in exc.errors()
        ]
        content = ErrorResponse(
            code="REQUEST_VALIDATION_ERROR",
            message="요청 값을 확인해 주세요.",
            details={"errors": errors},
        )
        return JSONResponse(
            status_code=422,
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

    generated_openapi = application.openapi

    def openapi_with_standard_validation_errors() -> dict:
        schema = generated_openapi()
        for path_item in schema.get("paths", {}).values():
            for method in ("get", "put", "post", "delete", "patch"):
                operation = path_item.get(method)
                if operation is None:
                    continue
                validation_response = operation.get("responses", {}).get("422")
                if validation_response is None:
                    continue
                response_schema = (
                    validation_response.get("content", {})
                    .get("application/json", {})
                    .get("schema")
                )
                if response_schema == {
                    "$ref": "#/components/schemas/HTTPValidationError"
                }:
                    validation_response["content"]["application/json"]["schema"] = {
                        "$ref": "#/components/schemas/ErrorResponse"
                    }
        return schema

    application.openapi = openapi_with_standard_validation_errors
    return application


app = create_app()
