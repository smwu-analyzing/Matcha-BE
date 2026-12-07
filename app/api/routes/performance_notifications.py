from datetime import UTC, datetime
from typing import Annotated, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request, Response, status
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.error import ErrorResponse
from app.schemas.notifications import (
    PerformanceExitNotificationRequest,
    PerformanceExitNotificationResponse,
)
from app.services.catalog import get_performance
from app.services.end_time_prediction import predict_resolved_end_time
from app.services.performance_notifications import (
    ExitNotificationUnavailable,
    cancel_performance_exit_notification,
    schedule_performance_exit_notification,
)

router = APIRouter()
NotificationClock = Callable[[], datetime]


def get_notification_clock() -> NotificationClock:
    return lambda: datetime.now(UTC)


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


def _raise_scheduling_error(error: ExitNotificationUnavailable) -> None:
    conflict_codes = {
        "NOTIFICATION_PREFERENCE_NOT_FOUND",
        "EXIT_NOTIFICATION_DISABLED",
        "PUSH_INSTALLATION_NOT_ACTIVE",
        "EXIT_NOTIFICATION_STATE_CHANGED",
        "EXIT_NOTIFICATION_ALREADY_PROCESSING",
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
    try:
        estimate = predict_resolved_end_time(
            db,
            performance_id=performance_id,
            model=_get_model(request),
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
            message="AI 입력값이 없는 회차입니다. 먼저 POST /performances/resolve로 회차를 확정해 주세요.",
            details={"performance_id": performance_id},
        )
    if not estimate.get("estimated_exit_at"):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="EXIT_TIME_NOT_AVAILABLE",
            message="공연장의 기본 퇴장 소요 시간이 없어 예상 퇴장 시각을 계산할 수 없습니다.",
            details={"performance_id": performance_id},
        )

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
            now=clock(),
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
