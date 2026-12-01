from fastapi import APIRouter

from app.api.routes import health, performances, places, venues

api_router = APIRouter()
api_router.include_router(health.router, prefix="/health", tags=["health"])
api_router.include_router(
    performances.router,
    prefix="/performances",
    tags=["performances"],
)
api_router.include_router(venues.router, prefix="/venues", tags=["venues"])
api_router.include_router(places.router, prefix="/places", tags=["places"])
