from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import NotificationJob, NotificationPreference, PushInstallation
from app.services import performance_notifications
from app.services.notification_jobs import (
    NotificationDeliveryError,
    NotificationTargetUnavailable,
    cancel_notification,
    dispatch_due_notifications,
    schedule_notification,
)
from app.services.push_installations import register_push_installation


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


class CountingSender:
    def __init__(self) -> None:
        self.job_ids: list[UUID] = []

    def send(self, *, fid: str, job: NotificationJob) -> str:
        self.job_ids.append(job.id)
        return f"projects/matcha/messages/{job.id}"


class CancellingSender(CountingSender):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        deduplication_key: str,
    ) -> None:
        super().__init__()
        self.session_factory = session_factory
        self.deduplication_key = deduplication_key

    def send(self, *, fid: str, job: NotificationJob) -> str:
        if not self.job_ids:
            with self.session_factory() as db:
                assert cancel_notification(
                    db,
                    deduplication_key=self.deduplication_key,
                )
        return super().send(fid=fid, job=job)


class ReplacingUnregisteredSender:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        installation_id: UUID,
        replacement_fid: str,
    ) -> None:
        self.session_factory = session_factory
        self.installation_id = installation_id
        self.replacement_fid = replacement_fid

    def send(self, *, fid: str, job: NotificationJob) -> str:
        with self.session_factory() as db:
            register_push_installation(
                db,
                installation_id=self.installation_id,
                fid=self.replacement_fid,
            )
        raise NotificationTargetUnavailable("FCM_UNREGISTERED")


class LockOrderSession:
    def __init__(self) -> None:
        self.locked_tables: list[str] = []

    def scalar(self, statement):
        table_name = statement.get_final_froms()[0].name
        assert statement._for_update_arg is not None
        self.locked_tables.append(table_name)
        if table_name == "notification_jobs":
            return None
        if table_name == "notification_preferences":
            return SimpleNamespace(
                exit_notification_enabled=True,
                advance_minutes=10,
            )
        if table_name == "push_installations":
            return SimpleNamespace(active=True)
        raise AssertionError(f"unexpected table: {table_name}")


def _register(client: TestClient, installation_id: UUID) -> None:
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={},
    )
    client.put(
        f"/api/v1/push-installations/{installation_id}",
        json={"fid": f"firebase-installation-id-{installation_id}"},
    )


def test_performance_schedule_uses_delivery_compatible_lock_order(
    monkeypatch,
) -> None:
    db = LockOrderSession()
    expected_job = SimpleNamespace(id=uuid4(), status="pending")
    monkeypatch.setattr(
        performance_notifications,
        "schedule_notification",
        lambda *args, **kwargs: expected_job,
    )

    def clock() -> datetime:
        assert db.locked_tables == [
            "notification_jobs",
            "notification_preferences",
            "push_installations",
        ]
        return datetime(2026, 12, 8, tzinfo=UTC)

    job = performance_notifications.schedule_performance_exit_notification(
        db,
        performance_id=1,
        installation_id=uuid4(),
        reference_at=datetime(2027, 1, 1, tzinfo=UTC),
        title="퇴장 알림",
        body="공연장을 나갈 시간입니다.",
        click_url=None,
        clock=clock,
    )

    assert job is expected_job
    assert db.locked_tables == [
        "notification_jobs",
        "notification_preferences",
        "push_installations",
    ]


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


def test_schedule_notification_skips_disabled_last_train_risk(
    client: TestClient, db_session: Session
) -> None:
    installation_id = uuid4()
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"last_train_risk_notification_enabled": False},
    )
    client.put(
        f"/api/v1/push-installations/{installation_id}",
        json={"fid": f"firebase-installation-id-{installation_id}"},
    )

    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="last_train_risk",
        reference_at=datetime(2026, 12, 5, 22, 0, tzinfo=UTC),
        deduplication_key="recommendation-disabled:last-train-risk",
        title="막차 위험 알림",
        body="계속 관람하면 막차를 놓칠 수 있어요.",
    )

    assert job is None


def test_schedule_notification_refreshes_stale_preference(
    client: TestClient,
    db_session: Session,
    test_engine: Engine,
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    preference = db_session.scalar(
        select(NotificationPreference).where(
            NotificationPreference.installation_id == installation_id
        )
    )
    assert preference is not None and preference.exit_notification_enabled is True
    with Session(test_engine) as other_session:
        other_session.execute(
            update(NotificationPreference)
            .where(NotificationPreference.installation_id == installation_id)
            .values(exit_notification_enabled=False)
        )
        other_session.commit()

    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=datetime(2026, 12, 8, 13, 0, tzinfo=UTC),
        deduplication_key="recommendation-stale-preference:exit",
        title="퇴장 알림",
        body="공연장을 나갈 시간입니다.",
    )

    assert job is None
    assert preference.exit_notification_enabled is False


def test_schedule_notification_rechecks_deactivated_installation(
    client: TestClient,
    db_session: Session,
    test_engine: Engine,
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    installation = db_session.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id
        )
    )
    assert installation is not None and installation.active is True
    with Session(test_engine) as other_session:
        other_session.execute(
            update(PushInstallation)
            .where(PushInstallation.installation_id == installation_id)
            .values(active=False)
        )
        other_session.commit()

    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="exit",
        reference_at=datetime(2026, 12, 8, 13, 0, tzinfo=UTC),
        deduplication_key="recommendation-stale-installation:exit",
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


def test_dispatch_rechecks_preference_before_delivery(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-disabled-after-schedule:exit",
    )
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"exit_notification_enabled": False},
    )
    sender = CountingSender()

    summary = dispatch_due_notifications(
        sessionmaker(bind=test_engine, expire_on_commit=False),
        sender=sender,
        now=now,
    )

    db_session.expire_all()
    cancelled_job = db_session.get(NotificationJob, job.id)
    assert summary.cancelled == 1
    assert sender.job_ids == []
    assert cancelled_job is not None
    assert cancelled_job.status == "cancelled"
    assert cancelled_job.last_error_code == "NOTIFICATION_PREFERENCE_DISABLED"


def test_dispatch_rechecks_last_train_risk_preference_before_delivery(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = schedule_notification(
        db_session,
        installation_id=installation_id,
        notification_type="last_train_risk",
        reference_at=now + timedelta(minutes=10),
        deduplication_key="recommendation-disabled:last-train-risk-dispatch",
        title="막차 위험 알림",
        body="계속 관람하면 막차를 놓칠 수 있어요.",
    )
    assert job is not None
    client.put(
        f"/api/v1/notification-preferences/{installation_id}",
        json={"last_train_risk_notification_enabled": False},
    )
    sender = CountingSender()

    summary = dispatch_due_notifications(
        sessionmaker(bind=test_engine, expire_on_commit=False),
        sender=sender,
        now=now,
    )

    db_session.expire_all()
    cancelled_job = db_session.get(NotificationJob, job.id)
    assert summary.cancelled == 1
    assert sender.job_ids == []
    assert cancelled_job is not None
    assert cancelled_job.status == "cancelled"
    assert cancelled_job.last_error_code == "NOTIFICATION_PREFERENCE_DISABLED"


def test_dispatch_releases_batch_locks_before_external_delivery(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    first = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-batch-first:exit",
    )
    second = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-batch-second:exit",
    )
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)
    sender = CancellingSender(
        factory,
        deduplication_key=second.deduplication_key,
    )

    summary = dispatch_due_notifications(factory, sender=sender, now=now)

    db_session.expire_all()
    assert summary.sent == 1
    assert summary.cancelled == 1
    assert sender.job_ids == [first.id]
    assert db_session.get(NotificationJob, second.id).status == "cancelled"


def test_dispatch_recovers_abandoned_claim(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    job = _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-abandoned:exit",
    )
    job.status = "processing"
    job.claim_token = uuid4()
    job.claimed_at = now - timedelta(minutes=10)
    db_session.commit()

    summary = dispatch_due_notifications(
        sessionmaker(bind=test_engine, expire_on_commit=False),
        sender=SuccessfulSender(),
        now=now,
        claim_timeout_seconds=300,
    )

    db_session.expire_all()
    recovered_job = db_session.get(NotificationJob, job.id)
    assert summary.sent == 1
    assert recovered_job is not None and recovered_job.status == "sent"
    assert recovered_job.attempt_count == 1
    assert recovered_job.claim_token is None
    assert recovered_job.claimed_at is None


def test_unregistered_delivery_does_not_deactivate_replacement_fid(
    client: TestClient, db_session: Session, test_engine: Engine
) -> None:
    installation_id = uuid4()
    _register(client, installation_id)
    now = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    _schedule_due_job(
        db_session,
        installation_id=installation_id,
        now=now,
        key="recommendation-fid-race:exit",
    )
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)
    replacement_fid = "firebase-installation-id-replacement"

    summary = dispatch_due_notifications(
        factory,
        sender=ReplacingUnregisteredSender(
            factory,
            installation_id=installation_id,
            replacement_fid=replacement_fid,
        ),
        now=now,
    )

    db_session.expire_all()
    installation = db_session.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id
        )
    )
    assert summary.failed == 1
    assert installation is not None
    assert installation.fcm_fid == replacement_fid
    assert installation.active is True
