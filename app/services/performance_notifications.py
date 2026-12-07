from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NotificationPreference, PushInstallation
from app.models.notification_job import NotificationJob
from app.services.notification_jobs import (
    NotificationType,
    cancel_notification,
    schedule_notification,
)


class PerformanceNotificationUnavailable(Exception):
    def __init__(self, code: str, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def exit_notification_key(*, performance_id: int, installation_id: UUID) -> str:
    return f"performance:{performance_id}:installation:{installation_id}:exit"


def last_train_risk_notification_key(
    *, performance_id: int, installation_id: UUID
) -> str:
    return (
        f"performance:{performance_id}:installation:{installation_id}:last_train_risk"
    )


def schedule_performance_exit_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
    reference_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
    clock: Callable[[], datetime],
) -> NotificationJob:
    return _schedule_performance_notification(
        db,
        performance_id=performance_id,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=reference_at,
        title=title,
        body=body,
        click_url=click_url,
        clock=clock,
    )


def schedule_performance_last_train_risk_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
    reference_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
    clock: Callable[[], datetime],
) -> NotificationJob:
    return _schedule_performance_notification(
        db,
        performance_id=performance_id,
        installation_id=installation_id,
        notification_type="last_train_risk",
        reference_at=reference_at,
        title=title,
        body=body,
        click_url=click_url,
        clock=clock,
    )


def _schedule_performance_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
    notification_type: NotificationType,
    reference_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
    clock: Callable[[], datetime],
) -> NotificationJob:
    is_exit = notification_type == "exit"
    deduplication_key = (
        exit_notification_key(
            performance_id=performance_id,
            installation_id=installation_id,
        )
        if is_exit
        else last_train_risk_notification_key(
            performance_id=performance_id,
            installation_id=installation_id,
        )
    )
    existing_job = db.scalar(
        select(NotificationJob)
        .where(NotificationJob.deduplication_key == deduplication_key)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    preference = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.installation_id == installation_id
        ).with_for_update()
    )
    if preference is None:
        raise PerformanceNotificationUnavailable(
            "NOTIFICATION_PREFERENCE_NOT_FOUND",
            "먼저 브라우저 설치의 알림 설정을 저장해 주세요.",
            details={"installation_id": str(installation_id)},
        )
    enabled = (
        preference.exit_notification_enabled
        if is_exit
        else preference.last_train_risk_notification_enabled
    )
    if not enabled:
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_DISABLED"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_DISABLED"
            ),
            (
                "퇴장 알림이 비활성화되어 있습니다."
                if is_exit
                else "막차 위험 알림이 비활성화되어 있습니다."
            ),
            details={"installation_id": str(installation_id)},
        )

    installation = db.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id,
            PushInstallation.active.is_(True),
        ).with_for_update()
    )
    if installation is None:
        raise PerformanceNotificationUnavailable(
            "PUSH_INSTALLATION_NOT_ACTIVE",
            "먼저 활성 FCM 설치 정보를 등록해 주세요.",
            details={"installation_id": str(installation_id)},
        )

    scheduled_at = reference_at - timedelta(minutes=preference.advance_minutes)
    if existing_job is not None and existing_job.status in {"sent", "processing"}:
        if _matches_existing_job(
            existing_job,
            notification_type=notification_type,
            scheduled_at=scheduled_at,
            title=title,
            body=body,
            click_url=click_url,
        ):
            return existing_job
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_STATE_CONFLICT"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_STATE_CONFLICT"
            ),
            "이미 발송됐거나 발송 처리 중인 알림을 다른 내용으로 변경할 수 없습니다.",
            details={
                "notification_id": str(existing_job.id),
                "status": existing_job.status,
            },
        )

    now = clock()
    if scheduled_at <= now:
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_TIME_ALREADY_PASSED"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_TIME_ALREADY_PASSED"
            ),
            "사전 알림 시각이 이미 지나 예약할 수 없습니다.",
            details={
                "reference_at": reference_at.isoformat(),
                "scheduled_at": scheduled_at.isoformat(),
                "advance_minutes": preference.advance_minutes,
            },
        )

    job = schedule_notification(
        db,
        installation_id=installation_id,
        notification_type=notification_type,
        reference_at=reference_at,
        deduplication_key=deduplication_key,
        title=title,
        body=body,
        click_url=click_url,
    )
    if job is None:
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_STATE_CHANGED"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_STATE_CHANGED"
            ),
            "알림 설정 또는 FCM 설치 상태가 변경되어 예약하지 못했습니다.",
            details={"installation_id": str(installation_id)},
        )
    return job


def _matches_existing_job(
    job: NotificationJob,
    *,
    notification_type: NotificationType,
    scheduled_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
) -> bool:
    return (
        job.notification_type == notification_type
        and job.scheduled_at == scheduled_at
        and job.title == title
        and job.body == body
        and job.click_url == click_url
    )


def cancel_performance_exit_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
) -> bool:
    return _cancel_performance_notification(
        db,
        performance_id=performance_id,
        installation_id=installation_id,
        notification_type="exit",
    )


def cancel_performance_last_train_risk_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
) -> bool:
    return _cancel_performance_notification(
        db,
        performance_id=performance_id,
        installation_id=installation_id,
        notification_type="last_train_risk",
    )


def _cancel_performance_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
    notification_type: NotificationType,
) -> bool:
    is_exit = notification_type == "exit"
    deduplication_key = (
        exit_notification_key(
            performance_id=performance_id,
            installation_id=installation_id,
        )
        if is_exit
        else last_train_risk_notification_key(
            performance_id=performance_id,
            installation_id=installation_id,
        )
    )
    job = db.scalar(
        select(NotificationJob)
        .where(NotificationJob.deduplication_key == deduplication_key)
        .execution_options(populate_existing=True)
    )
    if job is not None and job.status == "processing":
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_ALREADY_PROCESSING"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_ALREADY_PROCESSING"
            ),
            (
                "이미 발송 처리 중인 퇴장 알림은 취소할 수 없습니다."
                if is_exit
                else "이미 발송 처리 중인 막차 위험 알림은 취소할 수 없습니다."
            ),
            details={
                "performance_id": performance_id,
                "installation_id": str(installation_id),
            },
        )
    cancelled = cancel_notification(
        db,
        deduplication_key=deduplication_key,
        include_processing=False,
    )
    if cancelled:
        return True

    db.expire_all()
    current = db.scalar(
        select(NotificationJob).where(
            NotificationJob.deduplication_key == deduplication_key
        )
    )
    if current is not None and current.status == "processing":
        raise PerformanceNotificationUnavailable(
            (
                "EXIT_NOTIFICATION_ALREADY_PROCESSING"
                if is_exit
                else "LAST_TRAIN_RISK_NOTIFICATION_ALREADY_PROCESSING"
            ),
            (
                "이미 발송 처리 중인 퇴장 알림은 취소할 수 없습니다."
                if is_exit
                else "이미 발송 처리 중인 막차 위험 알림은 취소할 수 없습니다."
            ),
            details={
                "performance_id": performance_id,
                "installation_id": str(installation_id),
            },
        )
    return False


# 기존 호출자와 테스트의 이름 호환성을 유지한다.
ExitNotificationUnavailable = PerformanceNotificationUnavailable
