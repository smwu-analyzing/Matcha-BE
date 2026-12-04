from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import NotificationJob, PushInstallation
from app.services.notification_jobs import (
    NotificationDeliveryError,
    NotificationTargetUnavailable,
    cancel_notification,
    dispatch_due_notifications,
    schedule_notification,
)


class SuccessfulSender:
    def send(self, *, fid: str, job: NotificationJob) -> str:
        assert fid.startswith("firebase-installation-id-")
        return f"projects/matcha/messages/{job.id}"


class RetrySender:
    def send(self, *, fid: str, job: NotificationJob) -> str:
        raise NotificationDeliveryError("FCM_UNAVAILABLE")


class UnregisteredSender:
    def send(self, *, fid: str, job: NotificationJob) -> str:
        raise NotificationTargetUnavailable("FCM_UNREGISTERED")


def _register(client: TestClient, installation_id: UUID) -> None:
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={},
    )
    client.put(
        f"/api/v1/push-installations/{installation_id}",
        json={"fid": f"firebase-installation-id-{installation_id}"},
    )


def _schedule_due_job(
    db_session: Session,
    *,
    installation_id: UUID,
    now: datetime,
    key: str,
) -> NotificationJob:
    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=now + timedelta(minutes=10),
        deduplication_key=key,
        title="이제 공연장을 나갈 시간이에요",
        body="권장 퇴장 시각이 되었습니다.",
        click_url="https://smwu-matcha.vercel.app/return",
    )
    assert job is not None
    return job


def test_schedule_notification_applies_preference_and_updates_duplicate(
    client: TestClient, db_session: Session
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    reference_at = datetime(2026, 12, 5, 22, 0, tzinfo=UTC)

    first = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=reference_at,
        deduplication_key="recommendation-1:exit",
        title="퇴장 알림",
        body="공연장을 나갈 시간입니다.",
    )
    updated = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=reference_at + timedelta(minutes=5),
        deduplication_key="recommendation-1:exit",
        title="퇴장 알림",
        body="변경된 퇴장 시각입니다.",
    )

    assert first is not None and updated is not None
    assert updated.id == first.id
    assert updated.scheduled_at == reference_at - timedelta(minutes=5)
    assert db_session.scalar(select(func.count(NotificationJob.id))) == 1


def test_schedule_notification_skips_disabled_type(
    client: TestClient, db_session: Session
) -> None:
    installation_id = uuid4()
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"exit_notification_enabled": False},
    )
    client.put(
        f"/api/v1/push-installations/{installation_id}",
        json={"fid": f"firebase-installation-id-{installation_id}"},
    )

    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=datetime(2026, 12, 5, 22, 0, tzinfo=UTC),
        deduplication_key="recommendation-disabled:exit",
        title="퇴장 알림",
        body="공연장을 나갈 시간입니다.",
    )

    assert job is None


def test_cancel_notification_prevents_dispatch(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-cancelled:exit",
    )

    cancelled = cancel_notification(
        db_session, deduplication_key=job.deduplication_key
    )
    summary = dispatch_due_notifications(
        sessionmaker(bind=test_engine, expire_on_commit=False),
        sender=SuccessfulSender(),
        now=now,
    )

    db_session.expire_all()
    cancelled_job = db_session.get(NotificationJob, job.id)
    assert cancelled is True
    assert summary.sent == 0
    assert cancelled_job is not None and cancelled_job.status == "cancelled"


def test_dispatch_due_notification_marks_success(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-success:exit",
    )
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)

    summary = dispatch_due_notifications(
        factory, sender=SuccessfulSender(), now=now
    )

    db_session.expire_all()
    sent_job = db_session.get(NotificationJob, job.id)
    assert summary.sent == 1
    assert sent_job is not None
    assert sent_job.status == "sent"
    assert sent_job.attempt_count == 1
    assert sent_job.provider_message_id
    assert sent_job.sent_at == now


def test_dispatch_due_notification_retries_temporary_failure(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-retry:exit",
    )
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)

    summary = dispatch_due_notifications(
        factory,
        sender=RetrySender(),
        now=now,
        retry_delay_seconds=60,
    )

    db_session.expire_all()
    retry_job = db_session.get(NotificationJob, job.id)
    assert summary.retried == 1
    assert retry_job is not None
    assert retry_job.status == "retry"
    assert retry_job.next_attempt_at == now + timedelta(seconds=60)
    assert retry_job.last_error_code == "FCM_UNAVAILABLE"


def test_dispatch_due_notification_disables_unregistered_target(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-unregistered:exit",
    )
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)

    summary = dispatch_due_notifications(
        factory, sender=UnregisteredSender(), now=now
    )

    db_session.expire_all()
    failed_job = db_session.get(NotificationJob, job.id)
    installation = db_session.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id
        )
    )
    assert summary.failed == 1
    assert failed_job is not None and failed_job.status == "failed"
    assert installation is not None and installation.active is False
