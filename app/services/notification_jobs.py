from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.models.notification_job import NotificationJob
from app.models.notification_preference import NotificationPreference
from app.models.push_installation import PushInstallation

NotificationType = Literal["exit", "concert_end"]


class NotificationDeliveryError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code[:100]


class NotificationTargetUnavailable(NotificationDeliveryError):
    pass


class NotificationSender(Protocol):
    def send(self, *, fid: str, job: NotificationJob) -> str: ...


@dataclass(frozen=True)
class DispatchSummary:
    sent: int = 0
    retried: int = 0
    failed: int = 0
    cancelled: int = 0


def schedule_notification(
    db: Session,
    *,
    installation_id: UUID,
    notification_type: NotificationType,
    reference_at: datetime,
    deduplication_key: str,
    title: str,
    body: str,
    click_url: str | None = None,
) -> NotificationJob | None:
    """Create or update an unsent job from a recommendation-owned reference time."""
    if reference_at.tzinfo is None or reference_at.utcoffset() is None:
        raise ValueError("reference_at requires a timezone offset")
    if not deduplication_key or len(deduplication_key) > 200:
        raise ValueError("deduplication_key must contain 1 to 200 characters")
    if not title or len(title) > 100 or not body or len(body) > 500:
        raise ValueError("notification title or body is invalid")
    if click_url is not None and not click_url.startswith("https://"):
        raise ValueError("click_url must use HTTPS")

    preference = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.installation_id == installation_id
        )
    )
    installation = db.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id,
            PushInstallation.active.is_(True),
        )
    )
    if preference is None or installation is None:
        return None
    if notification_type == "exit" and not preference.exit_notification_enabled:
        return None
    if (
        notification_type == "concert_end"
        and not preference.concert_end_notification_enabled
    ):
        return None

    scheduled_at = reference_at - timedelta(minutes=preference.advance_minutes)
    values = {
        "installation_id": installation_id,
        "notification_type": notification_type,
        "scheduled_at": scheduled_at,
        "title": title,
        "body": body,
        "click_url": click_url,
        "status": "pending",
        "attempt_count": 0,
        "next_attempt_at": None,
        "provider_message_id": None,
        "last_error_code": None,
        "sent_at": None,
    }
    statement = (
        insert(NotificationJob)
        .values(
            id=uuid4(),
            deduplication_key=deduplication_key,
            **values,
        )
        .on_conflict_do_update(
            index_elements=[NotificationJob.deduplication_key],
            set_=values,
            where=NotificationJob.status != "sent",
        )
        .returning(NotificationJob)
    )
    job = db.scalars(
        statement.execution_options(populate_existing=True)
    ).one_or_none()
    if job is None:
        job = db.scalar(
            select(NotificationJob).where(
                NotificationJob.deduplication_key == deduplication_key
            )
        )
    db.commit()
    return job


def cancel_notification(db: Session, *, deduplication_key: str) -> bool:
    result = db.execute(
        update(NotificationJob)
        .where(
            NotificationJob.deduplication_key == deduplication_key,
            NotificationJob.status.in_(("pending", "retry")),
        )
        .values(status="cancelled", next_attempt_at=None)
    )
    db.commit()
    return bool(result.rowcount)


def dispatch_due_notifications(
    session_factory: sessionmaker[Session],
    *,
    sender: NotificationSender,
    now: datetime,
    batch_size: int = 100,
    retry_delay_seconds: int = 60,
) -> DispatchSummary:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now requires a timezone offset")

    sent = retried = failed = cancelled = 0
    with session_factory() as db:
        jobs = db.scalars(
            select(NotificationJob)
            .where(
                NotificationJob.status.in_(("pending", "retry")),
                NotificationJob.scheduled_at <= now,
                or_(
                    NotificationJob.next_attempt_at.is_(None),
                    NotificationJob.next_attempt_at <= now,
                ),
            )
            .order_by(NotificationJob.scheduled_at, NotificationJob.created_at)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()

        for job in jobs:
            installation = db.scalar(
                select(PushInstallation).where(
                    PushInstallation.installation_id == job.installation_id,
                    PushInstallation.active.is_(True),
                )
            )
            if installation is None:
                job.status = "cancelled"
                job.last_error_code = "PUSH_INSTALLATION_UNAVAILABLE"
                cancelled += 1
                continue

            job.attempt_count += 1
            try:
                message_id = sender.send(fid=installation.fcm_fid, job=job)
            except NotificationTargetUnavailable as exc:
                installation.active = False
                job.status = "failed"
                job.last_error_code = exc.code
                failed += 1
            except NotificationDeliveryError as exc:
                job.last_error_code = exc.code
                if job.attempt_count >= job.max_attempts:
                    job.status = "failed"
                    failed += 1
                else:
                    job.status = "retry"
                    job.next_attempt_at = now + timedelta(
                        seconds=retry_delay_seconds
                    )
                    retried += 1
            else:
                job.status = "sent"
                job.provider_message_id = message_id[:255]
                job.last_error_code = None
                job.next_attempt_at = None
                job.sent_at = now
                sent += 1

        db.commit()

    return DispatchSummary(
        sent=sent,
        retried=retried,
        failed=failed,
        cancelled=cancelled,
    )
