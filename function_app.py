import logging
from datetime import UTC, datetime

import azure.functions as func

from app.clients.firebase_messaging import (
    FirebaseConfigurationError,
    FirebaseNotificationSender,
)
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.notification_jobs import dispatch_due_notifications

app = func.FunctionApp()


@app.timer_trigger(
    schedule="0 * * * * *",
    arg_name="timer",
    run_on_startup=False,
    use_monitor=True,
)
def dispatch_notifications(timer: func.TimerRequest) -> None:
    settings = get_settings()
    try:
        sender = FirebaseNotificationSender.from_settings(settings)
    except FirebaseConfigurationError as exc:
        logging.error("Notification dispatcher is not configured: %s", exc)
        return

    summary = dispatch_due_notifications(
        get_session_factory(),
        sender=sender,
        now=datetime.now(UTC),
        batch_size=settings.notification_dispatch_batch_size,
        retry_delay_seconds=settings.notification_retry_delay_seconds,
        claim_timeout_seconds=settings.notification_claim_timeout_seconds,
    )
    logging.info(
        "Notification dispatch completed: sent=%d retried=%d failed=%d cancelled=%d",
        summary.sent,
        summary.retried,
        summary.failed,
        summary.cancelled,
    )
