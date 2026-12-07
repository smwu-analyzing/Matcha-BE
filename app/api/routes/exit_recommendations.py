from datetime import datetime
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.routes.performances import _estimate_exit
from app.clients.odsay import OdsayClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.error import ErrorResponse
from app.schemas.exit_recommendations import (
    ExitRecommendationRequest,
    ExitRecommendationResponse,
    LastTrainResponse,
)
from app.services.catalog import get_performance
from app.services.exit_recommendation import recommend_exit, route_legs
from app.services.last_train import check_last_train

router = APIRouter()


@lru_cache
def _cached_odsay_client(
    api_key: str,
    base_url: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
    cache_max_entries: int,
) -> OdsayClient:
    return OdsayClient(
        api_key=api_key,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
        cache_max_entries=cache_max_entries,
    )


def get_odsay_client(
    settings: Annotated[Settings, Depends(get_settings)],
) -> OdsayClient:
    return _cached_odsay_client(
        settings.odsay_api_key,
        settings.odsay_api_base_url,
        settings.odsay_timeout_seconds,
        settings.odsay_cache_ttl_seconds,
        settings.odsay_cache_max_entries,
    )


def _load_exit_estimate(db: Session, request: Request, performance_id: int):
    try:
        performance = get_performance(db, performance_id)
        if performance is None:
            raise APIError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="RESOURCE_NOT_FOUND",
                message="공연 회차를 찾을 수 없습니다.",
                details={"resource": "performance", "id": performance_id},
            )
        exit_estimate = _estimate_exit(db, request, performance_id, {}, required=True)
    finally:
        db.rollback()
    if not exit_estimate or not exit_estimate.get("estimated_exit_at"):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EXIT_TIME_NOT_AVAILABLE",
            message="공연장의 기본 퇴장 소요 시간이 등록되어 있지 않아 퇴장 시각을 계산할 수 없습니다.",
            details={"performance_id": performance_id},
        )
    return performance, exit_estimate


@router.post(
    "",
    response_model=ExitRecommendationResponse,
    summary="권장 퇴장 시각 조회",
    description=(
        "AI 퇴장 예상 시각과 지하철 막차 시간표를 비교해 막차 위험도와 권장 퇴장 시각을 반환합니다. "
        "train_departure_at을 보내면 기차 출발 시각도 함께 고려합니다. "
        "막차를 확인할 수 없으면 risk=unknown으로 응답합니다."
    ),
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": "공연 회차 없음"},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse, "description": "AI 예측 또는 퇴장 시각 계산 불가"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse, "description": "AI 모델을 사용할 수 없음"},
    },
)
async def create_exit_recommendation(
    body: ExitRecommendationRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    client: Annotated[OdsayClient, Depends(get_odsay_client)],
) -> ExitRecommendationResponse:
    performance, exit_estimate = await run_in_threadpool(
        _load_exit_estimate, db, request, body.performance_id
    )

    exit_at = datetime.fromisoformat(exit_estimate["estimated_exit_at"])
    check = await check_last_train(
        client,
        origin_latitude=performance.venue.location.latitude,
        origin_longitude=performance.venue.location.longitude,
        destination_latitude=body.destination.latitude,
        destination_longitude=body.destination.longitude,
        exit_at=exit_at,
    )
    return ExitRecommendationResponse(
        performance_id=body.performance_id,
        destination=body.destination,
        train_departure_at=body.train_departure_at,
        exit_estimate=exit_estimate,
        **recommend_exit(exit_estimate, check, exit_at, body.train_departure_at),
        last_train=LastTrainResponse(
            status=check.status,
            reason=check.reason,
            boarding_station=check.boarding_station,
            station_arrival_at=check.station_arrival_at,
            last_departure_at=check.last_departure_at,
        ),
        route=route_legs(check),
    )
