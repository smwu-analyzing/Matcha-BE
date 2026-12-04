from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings
from app.core.exceptions import APIError
from app.schemas.error import ErrorResponse


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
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

    @application.get("/", tags=["system"])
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
