from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response, status
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.clients.odsay import OdsayClient
from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.db.session import get_db, get_session_factory
from app.schemas.error import ErrorResponse
from app.schemas.exit_recommendations import LastTrainResponse
from app.schemas.notifications import (
    PerformanceExitNotificationRequest,
    PerformanceExitNotificationResponse,
    PerformanceLastTrainRiskNotificationRequest,
    PerformanceLastTrainRiskNotificationResponse,
)
from app.services.catalog import get_performance
from app.services.end_time_prediction import predict_resolved_end_time
from app.services.exit_recommendation import recommend_exit, route_legs
from app.services.last_train import LastTrainCheck, check_last_train
from app.services.performance_notifications import (
    ExitNotificationUnavailable,
    cancel_performance_exit_notification,
    cancel_performance_last_train_risk_notification,
    schedule_performance_exit_notification,
    schedule_performance_last_train_risk_notification,
)

router = APIRouter()
NotificationClock = Callable[[], datetime]


@dataclass(frozen=True)
class LastTrainAnalysisInput:
    origin_latitude: float
    origin_longitude: float
    estimate: dict


@dataclass(frozen=True)
class NotificationJobResult:
    id: UUID
    scheduled_at: datetime
    status: str


def get_notification_clock() -> NotificationClock:
    return lambda: datetime.now(UTC)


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


def _get_model(request: Request):
    model = getattr(request.app.state, "end_time_model", None)
    if model is None:
        raise APIError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="END_TIME_MODEL_NOT_LOADED",
            message="공연 종료 시각 예측 모델을 사용할 수 없습니다.",
        )
    return model


def _get_performance_or_raise(db: Session, performance_id: int):
    performance = get_performance(db, performance_id)
    if performance is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연 회차를 찾을 수 없습니다.",
            details={"resource": "performance", "id": performance_id},
        )
    return performance


def _get_exit_estimate(
    db: Session,
    request: Request,
    performance_id: int,
) -> dict:
    return _predict_exit_estimate(
        db,
        model=_get_model(request),
        performance_id=performance_id,
    )


def _predict_exit_estimate(
    db: Session,
    *,
    model,
    performance_id: int,
) -> dict:
    try:
        estimate = predict_resolved_end_time(
            db,
            performance_id=performance_id,
            model=model,
        )
    except (ValueError, RuntimeError) as exc:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="END_TIME_PREDICTION_FAILED",
            message="공연 종료 시각을 예측할 수 없습니다.",
            details={"reason": str(exc)},
        ) from exc
    if estimate is None:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="AI_INPUT_NOT_RESOLVED",
            message=(
                "AI 입력값이 없는 회차입니다. 먼저 POST /performances/resolve로 "
                "회차를 확정해 주세요."
            ),
            details={"performance_id": performance_id},
        )
    if not estimate.get("estimated_exit_at"):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EXIT_TIME_NOT_AVAILABLE",
            message="공연장의 기본 퇴장 소요 시간이 없어 예상 퇴장 시각을 계산할 수 없습니다.",
            details={"performance_id": performance_id},
        )
    return estimate


def _prepare_last_train_analysis(
    session_factory: sessionmaker[Session],
    *,
    model,
    performance_id: int,
) -> LastTrainAnalysisInput:
    with session_factory() as db:
        performance = _get_performance_or_raise(db, performance_id)
        estimate = _predict_exit_estimate(
            db,
            model=model,
            performance_id=performance_id,
        )
        return LastTrainAnalysisInput(
            origin_latitude=performance.venue.location.latitude,
            origin_longitude=performance.venue.location.longitude,
            estimate=estimate,
        )


def _schedule_last_train_risk(
    session_factory: sessionmaker[Session],
    *,
    performance_id: int,
    installation_id: UUID,
    reference_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
    clock: NotificationClock,
) -> NotificationJobResult:
    with session_factory() as db:
        job = schedule_performance_last_train_risk_notification(
            db,
            performance_id=performance_id,
            installation_id=installation_id,
            reference_at=reference_at,
            title=title,
            body=body,
            click_url=click_url,
            clock=clock,
        )
        return NotificationJobResult(
            id=job.id,
            scheduled_at=job.scheduled_at,
            status=job.status,
        )


def _cancel_last_train_risk(
    session_factory: sessionmaker[Session],
    *,
    performance_id: int,
    installation_id: UUID,
) -> bool:
    with session_factory() as db:
        return cancel_performance_last_train_risk_notification(
            db,
            performance_id=performance_id,
            installation_id=installation_id,
        )


def _raise_scheduling_error(error: ExitNotificationUnavailable) -> None:
    conflict_codes = {
        "NOTIFICATION_PREFERENCE_NOT_FOUND",
        "EXIT_NOTIFICATION_DISABLED",
        "PUSH_INSTALLATION_NOT_ACTIVE",
        "EXIT_NOTIFICATION_STATE_CHANGED",
        "EXIT_NOTIFICATION_ALREADY_PROCESSING",
        "LAST_TRAIN_RISK_NOTIFICATION_DISABLED",
        "LAST_TRAIN_RISK_NOTIFICATION_STATE_CHANGED",
        "LAST_TRAIN_RISK_NOTIFICATION_ALREADY_PROCESSING",
        "EXIT_NOTIFICATION_STATE_CONFLICT",
        "LAST_TRAIN_RISK_NOTIFICATION_STATE_CONFLICT",
    }
    raise APIError(
        status_code=(
            status.HTTP_409_CONFLICT
            if error.code in conflict_codes
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        ),
        code=error.code,
        message=error.message,
        details=error.details,
    ) from error


def _raise_last_train_lookup_error(check: LastTrainCheck) -> None:
    reason = check.reason or "LAST_TRAIN_NOT_AVAILABLE"
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    if reason == "ODSAY_NOT_CONFIGURED":
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif reason == "ODSAY_TIMEOUT":
        status_code = status.HTTP_504_GATEWAY_TIMEOUT
    elif reason in {
        "ODSAY_UNAVAILABLE",
        "ODSAY_API_ERROR",
        "ODSAY_INVALID_RESPONSE",
    }:
        status_code = status.HTTP_502_BAD_GATEWAY
    raise APIError(
        status_code=status_code,
        code="LAST_TRAIN_RISK_NOT_AVAILABLE",
        message="목적지까지의 막차 위험 기준 시각을 계산할 수 없습니다.",
        details={"reason": reason},
    )


def _last_train_response(check: LastTrainCheck) -> LastTrainResponse:
    return LastTrainResponse(
        status=check.status,
        reason=check.reason,
        boarding_station=check.boarding_station,
        station_arrival_at=check.station_arrival_at,
        last_departure_at=check.last_departure_at,
    )


@router.post(
    "/{performance_id}/notifications/exit",
    response_model=PerformanceExitNotificationResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
    },
    summary="AI 예상 퇴장 시각 알림 예약",
    description=(
        "확정된 공연 회차의 AI P90 종료 예상과 공연장 기본 퇴장 시간을 이용해 "
        "예상 퇴장 시각을 계산하고, 설치별 사전 알림 설정을 적용해 FCM 발송 작업을 "
        "생성하거나 갱신합니다."
    ),
)
def save_performance_exit_notification(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    payload: PerformanceExitNotificationRequest,
    request: Request,
    db: Session = Depends(get_db),
    clock: NotificationClock = Depends(get_notification_clock),
) -> PerformanceExitNotificationResponse:
    performance = _get_performance_or_raise(db, performance_id)
    estimate = _get_exit_estimate(db, request, performance_id)

    reference_at = datetime.fromisoformat(estimate["estimated_exit_at"])
    try:
        job = schedule_performance_exit_notification(
            db,
            performance_id=performance_id,
            installation_id=payload.installation_id,
            reference_at=reference_at,
            title="곧 공연장을 나갈 시간이에요",
            body=f"{performance.concert_name}의 AI 예상 퇴장 시각이 다가오고 있어요.",
            click_url=str(payload.click_url) if payload.click_url is not None else None,
            clock=clock,
        )
    except ExitNotificationUnavailable as exc:
        _raise_scheduling_error(exc)

    return PerformanceExitNotificationResponse(
        notification_id=job.id,
        performance_id=performance_id,
        installation_id=payload.installation_id,
        reference_at=reference_at,
        scheduled_at=job.scheduled_at,
        status=job.status,
    )


@router.post(
    "/{performance_id}/notifications/last-train-risk",
    response_model=PerformanceLastTrainRiskNotificationResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_502_BAD_GATEWAY: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
    summary="ODsay 막차 위험 알림 예약",
    description=(
        "AI 종료 예상과 ODsay 대중교통 경로·막차 시간표를 비교해 조기 퇴장이 "
        "필요한 경우에만 막차 위험 알림을 예약하거나 갱신합니다. 위험이 없으면 "
        "기존 대기 예약을 취소하고 scheduled=false를 반환합니다."
    ),
)
async def save_performance_last_train_risk_notification(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    payload: PerformanceLastTrainRiskNotificationRequest,
    request: Request,
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
    clock: NotificationClock = Depends(get_notification_clock),
    client: OdsayClient = Depends(get_odsay_client),
) -> PerformanceLastTrainRiskNotificationResponse:
    destination_name = payload.destination.name.strip()
    if not destination_name:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DESTINATION_NAME",
            message="목적지 이름은 공백일 수 없습니다.",
            details={"field": "destination.name"},
        )

    analysis = await run_in_threadpool(
        _prepare_last_train_analysis,
        session_factory,
        model=_get_model(request),
        performance_id=performance_id,
    )
    estimate = analysis.estimate
    exit_at = datetime.fromisoformat(estimate["estimated_exit_at"])
    check = await check_last_train(
        client,
        origin_latitude=analysis.origin_latitude,
        origin_longitude=analysis.origin_longitude,
        destination_latitude=payload.destination.latitude,
        destination_longitude=payload.destination.longitude,
        exit_at=exit_at,
    )
    recommendation = recommend_exit(estimate, check, exit_at)
    if recommendation["risk"] == "unknown":
        _raise_last_train_lookup_error(check)

    reference_at = recommendation["recommended_exit_at"]
    latest_leave_at = recommendation["latest_leave_at"]
    assert reference_at is not None and latest_leave_at is not None

    job = None
    if recommendation["risk"] == "safe":
        try:
            await run_in_threadpool(
                _cancel_last_train_risk,
                session_factory,
                performance_id=performance_id,
                installation_id=payload.installation_id,
            )
        except ExitNotificationUnavailable as exc:
            _raise_scheduling_error(exc)
    else:
        try:
            job = await run_in_threadpool(
                _schedule_last_train_risk,
                session_factory,
                performance_id=performance_id,
                installation_id=payload.installation_id,
                reference_at=reference_at,
                title="막차를 타려면 곧 출발해야 해요",
                body=(
                    f"{destination_name}행 막차를 타려면 권장 퇴장 시각을 확인해 주세요."
                ),
                click_url=(
                    str(payload.click_url) if payload.click_url is not None else None
                ),
                clock=clock,
            )
        except ExitNotificationUnavailable as exc:
            _raise_scheduling_error(exc)

    return PerformanceLastTrainRiskNotificationResponse(
        notification_id=job.id if job is not None else None,
        performance_id=performance_id,
        installation_id=payload.installation_id,
        scheduled=job is not None,
        reference_at=reference_at if job is not None else None,
        scheduled_at=job.scheduled_at if job is not None else None,
        status=job.status if job is not None else None,
        destination=payload.destination.model_copy(update={"name": destination_name}),
        risk=recommendation["risk"],
        latest_leave_at=latest_leave_at,
        recommended_exit_at=reference_at,
        last_train=_last_train_response(check),
        route=route_legs(check),
    )


@router.delete(
    "/{performance_id}/notifications/exit/{installation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
    summary="AI 예상 퇴장 시각 알림 취소",
)
def delete_performance_exit_notification(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    installation_id: Annotated[UUID, Path(description="브라우저 설치 UUID")],
    db: Session = Depends(get_db),
) -> Response:
    _get_performance_or_raise(db, performance_id)
    try:
        cancelled = cancel_performance_exit_notification(
            db,
            performance_id=performance_id,
            installation_id=installation_id,
        )
    except ExitNotificationUnavailable as exc:
        _raise_scheduling_error(exc)
    if not cancelled:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="EXIT_NOTIFICATION_NOT_FOUND",
            message="취소할 퇴장 알림 예약을 찾을 수 없습니다.",
            details={
                "performance_id": performance_id,
                "installation_id": str(installation_id),
            },
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{performance_id}/notifications/last-train-risk/{installation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
    summary="막차 위험 알림 취소",
)
def delete_performance_last_train_risk_notification(
    performance_id: Annotated[int, Path(description="내부 공연 회차 식별자")],
    installation_id: Annotated[UUID, Path(description="브라우저 설치 UUID")],
    db: Session = Depends(get_db),
) -> Response:
    _get_performance_or_raise(db, performance_id)
    try:
        cancelled = cancel_performance_last_train_risk_notification(
            db,
            performance_id=performance_id,
            installation_id=installation_id,
        )
    except ExitNotificationUnavailable as exc:
        _raise_scheduling_error(exc)
    if not cancelled:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="LAST_TRAIN_RISK_NOTIFICATION_NOT_FOUND",
            message="취소할 막차 위험 알림 예약을 찾을 수 없습니다.",
            details={
                "performance_id": performance_id,
                "installation_id": str(installation_id),
            },
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
