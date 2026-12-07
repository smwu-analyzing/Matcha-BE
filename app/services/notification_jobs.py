from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.models.notification_job import NotificationJob
from app.models.notification_preference import NotificationPreference
from app.models.push_installation import PushInstallation

NotificationType = Literal["exit", "last_train_risk"]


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


@dataclass(frozen=True)
class ClaimedNotification:
    job_id: UUID
    claim_token: UUID


@dataclass(frozen=True)
class DeliveryContext:
    job: NotificationJob
    fid: str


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
        select(NotificationPreference)
        .where(NotificationPreference.installation_id == installation_id)
        .execution_options(populate_existing=True)
    )
    installation = db.scalar(
        select(PushInstallation)
        .where(
            PushInstallation.installation_id == installation_id,
            PushInstallation.active.is_(True),
        )
        .execution_options(populate_existing=True)
    )
    if preference is None or installation is None:
        return None
    if notification_type == "exit" and not preference.exit_notification_enabled:
        return None
    if (
        notification_type == "last_train_risk"
        and not preference.last_train_risk_notification_enabled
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
        "claim_token": None,
        "claimed_at": None,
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
            where=NotificationJob.status.notin_(("sent", "processing")),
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


def cancel_notification(
    db: Session,
    *,
    deduplication_key: str,
    include_processing: bool = True,
) -> bool:
    cancellable_statuses = (
        ("pending", "retry", "processing")
        if include_processing
        else ("pending", "retry")
    )
    result = db.execute(
        update(NotificationJob)
        .where(
            NotificationJob.deduplication_key == deduplication_key,
            NotificationJob.status.in_(cancellable_statuses),
        )
        .values(
            status="cancelled",
            next_attempt_at=None,
            claim_token=None,
            claimed_at=None,
        )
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
    claim_timeout_seconds: int = 300,
) -> DispatchSummary:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now requires a timezone offset")
    if claim_timeout_seconds < 1:
        raise ValueError("claim_timeout_seconds must be positive")

    sent = retried = failed = cancelled = 0
    claims = _claim_due_notifications(
        session_factory,
        now=now,
        batch_size=batch_size,
        claim_timeout_seconds=claim_timeout_seconds,
    )

    for claim in claims:
        context, was_cancelled = _prepare_delivery(
            session_factory,
            claim=claim,
        )
        if context is None:
            if was_cancelled:
                cancelled += 1
            continue

        try:
            message_id = sender.send(fid=context.fid, job=context.job)
        except NotificationDeliveryError as exc:
            outcome = _finalize_delivery(
                session_factory,
                claim=claim,
                now=now,
                retry_delay_seconds=retry_delay_seconds,
                attempted_fid=context.fid,
                error=exc,
            )
        else:
            outcome = _finalize_delivery(
                session_factory,
                claim=claim,
                now=now,
                retry_delay_seconds=retry_delay_seconds,
                attempted_fid=context.fid,
                message_id=message_id,
            )

        if outcome == "sent":
            sent += 1
        elif outcome == "retry":
            retried += 1
        elif outcome == "failed":
            failed += 1
        elif outcome == "cancelled":
            cancelled += 1

    return DispatchSummary(
        sent=sent,
        retried=retried,
        failed=failed,
        cancelled=cancelled,
    )


def _claim_due_notifications(
    session_factory: sessionmaker[Session],
    *,
    now: datetime,
    batch_size: int,
    claim_timeout_seconds: int,
) -> list[ClaimedNotification]:
    expired_before = now - timedelta(seconds=claim_timeout_seconds)
    with session_factory() as db:
        db.execute(
            update(NotificationJob)
            .where(
                NotificationJob.status == "processing",
                NotificationJob.claimed_at <= expired_before,
            )
            .values(
                status="retry",
                next_attempt_at=now,
                claim_token=None,
                claimed_at=None,
                last_error_code="DISPATCH_CLAIM_EXPIRED",
            )
        )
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
            job.status = "processing"
            job.claim_token = uuid4()
            job.claimed_at = now
            job.next_attempt_at = None
        claims = [
            ClaimedNotification(job_id=job.id, claim_token=job.claim_token)
            for job in jobs
            if job.claim_token is not None
        ]
        db.commit()
        return claims


def _prepare_delivery(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedNotification,
) -> tuple[DeliveryContext | None, bool]:
    with session_factory() as db:
        job = db.scalar(
            select(NotificationJob).where(
                NotificationJob.id == claim.job_id,
                NotificationJob.status == "processing",
                NotificationJob.claim_token == claim.claim_token,
            )
        )
        if job is None:
            current = db.get(NotificationJob, claim.job_id)
            return None, current is not None and current.status == "cancelled"

        preference = db.scalar(
            select(NotificationPreference).where(
                NotificationPreference.installation_id == job.installation_id
            )
        )
        installation = db.scalar(
            select(PushInstallation).where(
                PushInstallation.installation_id == job.installation_id,
                PushInstallation.active.is_(True),
            )
        )
        if preference is None or not _preference_enabled(preference, job):
            _cancel_claim(job, "NOTIFICATION_PREFERENCE_DISABLED")
            db.commit()
            return None, True
        if installation is None:
            _cancel_claim(job, "PUSH_INSTALLATION_UNAVAILABLE")
            db.commit()
            return None, True

        return DeliveryContext(job=job, fid=installation.fcm_fid), False


def _preference_enabled(
    preference: NotificationPreference,
    job: NotificationJob,
) -> bool:
    if job.notification_type == "exit":
        return preference.exit_notification_enabled
    return preference.last_train_risk_notification_enabled


def _cancel_claim(job: NotificationJob, error_code: str) -> None:
    job.status = "cancelled"
    job.next_attempt_at = None
    job.claim_token = None
    job.claimed_at = None
    job.last_error_code = error_code


def _finalize_delivery(
    session_factory: sessionmaker[Session],
    *,
    claim: ClaimedNotification,
    now: datetime,
    retry_delay_seconds: int,
    attempted_fid: str,
    message_id: str | None = None,
    error: NotificationDeliveryError | None = None,
) -> str | None:
    with session_factory() as db:
        job = db.scalar(
            select(NotificationJob)
            .where(
                NotificationJob.id == claim.job_id,
                NotificationJob.status == "processing",
                NotificationJob.claim_token == claim.claim_token,
            )
            .with_for_update()
        )
        if job is None:
            current = db.get(NotificationJob, claim.job_id)
            if current is not None and current.status == "cancelled":
                return "cancelled"
            return None

        job.attempt_count += 1
        job.claim_token = None
        job.claimed_at = None

        if error is None:
            job.status = "sent"
            job.provider_message_id = (message_id or "")[:255]
            job.last_error_code = None
            job.next_attempt_at = None
            job.sent_at = now
            outcome = "sent"
        elif isinstance(error, NotificationTargetUnavailable):
            db.execute(
                update(PushInstallation)
                .where(
                    PushInstallation.installation_id == job.installation_id,
                    PushInstallation.fcm_fid == attempted_fid,
                    PushInstallation.active.is_(True),
                )
                .values(active=False, updated_at=func.now())
            )
            job.status = "failed"
            job.last_error_code = error.code
            job.next_attempt_at = None
            outcome = "failed"
        elif job.attempt_count >= job.max_attempts:
            job.status = "failed"
            job.last_error_code = error.code
            job.next_attempt_at = None
            outcome = "failed"
        else:
            job.status = "retry"
            job.last_error_code = error.code
            job.next_attempt_at = now + timedelta(seconds=retry_delay_seconds)
            outcome = "retry"

        db.commit()
        return outcome
