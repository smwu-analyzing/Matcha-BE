from fastapi import APIRouter

from app.api.routes import (
    exit_recommendations,
    health,
    notifications,
    performance_notifications,
    performances,
    places,
    push_installations,
    transit,
    venues,
)

api_router = APIRouter()
api_router.include_router(health.router, prefix="/health", tags=["상태"])
api_router.include_router(
    performances.router,
    prefix="/performances",
    tags=["공연"],
)
api_router.include_router(
    performance_notifications.router,
    prefix="/performances",
    tags=["알림"],
)
api_router.include_router(venues.router, prefix="/venues", tags=["공연장"])
api_router.include_router(places.router, prefix="/places", tags=["장소"])
api_router.include_router(transit.router, prefix="/routes", tags=["경로"])
api_router.include_router(
    exit_recommendations.router,
    prefix="/exit-recommendations",
    tags=["경로"],
)
api_router.include_router(
    notifications.router,
    prefix="/notification-preferences",
    tags=["알림"],
)
api_router.include_router(
    push_installations.router,
    prefix="/push-installations",
    tags=["알림"],
)
