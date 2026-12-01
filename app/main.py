from fastapi import FastAPI

from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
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
