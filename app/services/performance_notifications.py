from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import NotificationPreference, PushInstallation
from app.models.notification_job import NotificationJob
from app.services.notification_jobs import cancel_notification, schedule_notification


class ExitNotificationUnavailable(Exception):
    def __init__(self, code: str, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def exit_notification_key(*, performance_id: int, installation_id: UUID) -> str:
    return f"performance:{performance_id}:installation:{installation_id}:exit"


def schedule_performance_exit_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
    reference_at: datetime,
    title: str,
    body: str,
    click_url: str | None,
    now: datetime,
) -> NotificationJob:
    preference = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.installation_id == installation_id
        ).with_for_update()
    )
    if preference is None:
        raise ExitNotificationUnavailable(
            "NOTIFICATION_PREFERENCE_NOT_FOUND",
            "먼저 브라우저 설치의 알림 설정을 저장해 주세요.",
            details={"installation_id": str(installation_id)},
        )
    if not preference.exit_notification_enabled:
        raise ExitNotificationUnavailable(
            "EXIT_NOTIFICATION_DISABLED",
            "퇴장 알림이 비활성화되어 있습니다.",
            details={"installation_id": str(installation_id)},
        )

    installation = db.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id,
            PushInstallation.active.is_(True),
        ).with_for_update()
    )
    if installation is None:
        raise ExitNotificationUnavailable(
            "PUSH_INSTALLATION_NOT_ACTIVE",
            "먼저 활성 FCM 설치 정보를 등록해 주세요.",
            details={"installation_id": str(installation_id)},
        )

    scheduled_at = reference_at - timedelta(minutes=preference.advance_minutes)
    if scheduled_at <= now:
        raise ExitNotificationUnavailable(
            "EXIT_NOTIFICATION_TIME_ALREADY_PASSED",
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
        notification_type="exit",
        reference_at=reference_at,
        deduplication_key=exit_notification_key(
            performance_id=performance_id,
            installation_id=installation_id,
        ),
        title=title,
        body=body,
        click_url=click_url,
    )
    if job is None:
        raise ExitNotificationUnavailable(
            "EXIT_NOTIFICATION_STATE_CHANGED",
            "알림 설정 또는 FCM 설치 상태가 변경되어 예약하지 못했습니다.",
            details={"installation_id": str(installation_id)},
        )
    return job


def cancel_performance_exit_notification(
    db: Session,
    *,
    performance_id: int,
    installation_id: UUID,
) -> bool:
    deduplication_key = exit_notification_key(
        performance_id=performance_id,
        installation_id=installation_id,
    )
    job = db.scalar(
        select(NotificationJob)
        .where(NotificationJob.deduplication_key == deduplication_key)
        .execution_options(populate_existing=True)
    )
    if job is not None and job.status == "processing":
        raise ExitNotificationUnavailable(
            "EXIT_NOTIFICATION_ALREADY_PROCESSING",
            "이미 발송 처리 중인 퇴장 알림은 취소할 수 없습니다.",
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
        raise ExitNotificationUnavailable(
            "EXIT_NOTIFICATION_ALREADY_PROCESSING",
            "이미 발송 처리 중인 퇴장 알림은 취소할 수 없습니다.",
            details={
                "performance_id": performance_id,
                "installation_id": str(installation_id),
            },
        )
    return False
