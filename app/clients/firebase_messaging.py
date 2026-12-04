import json

import firebase_admin
from firebase_admin import credentials, exceptions, messaging

from app.core.config import Settings
from app.models.notification_job import NotificationJob
from app.services.notification_jobs import (
    NotificationDeliveryError,
    NotificationTargetUnavailable,
)


class FirebaseConfigurationError(Exception):
    pass


class FirebaseNotificationSender:
    _APP_NAME = "matcha-notifications"

    def __init__(self, firebase_app: firebase_admin.App) -> None:
        self._firebase_app = firebase_app

    @classmethod
    def from_settings(cls, settings: Settings) -> "FirebaseNotificationSender":
        service_account: dict[str, object] | None = None
        if settings.firebase_service_account_json is not None:
            try:
                parsed = json.loads(
                    settings.firebase_service_account_json.get_secret_value()
                )
            except (json.JSONDecodeError, TypeError) as exc:
                raise FirebaseConfigurationError(
                    "FIREBASE_SERVICE_ACCOUNT_JSON is invalid"
                ) from exc
            if not isinstance(parsed, dict):
                raise FirebaseConfigurationError(
                    "FIREBASE_SERVICE_ACCOUNT_JSON must be an object"
                )
            service_account = parsed

        project_id = settings.firebase_project_id or str(
            (service_account or {}).get("project_id", "")
        )
        if not project_id:
            raise FirebaseConfigurationError("FIREBASE_PROJECT_ID is required")

        try:
            firebase_app = firebase_admin.get_app(cls._APP_NAME)
        except ValueError:
            credential = (
                credentials.Certificate(service_account)
                if service_account is not None
                else credentials.ApplicationDefault()
            )
            firebase_app = firebase_admin.initialize_app(
                credential,
                {"projectId": project_id},
                name=cls._APP_NAME,
            )
        return cls(firebase_app)

    def send(self, *, fid: str, job: NotificationJob) -> str:
        webpush = None
        if job.click_url is not None:
            webpush = messaging.WebpushConfig(
                fcm_options=messaging.WebpushFCMOptions(link=job.click_url)
            )
        message = messaging.Message(
            fid=fid,
            notification=messaging.Notification(
                title=job.title,
                body=job.body,
            ),
            data={
                "notification_id": str(job.id),
                "notification_type": job.notification_type,
            },
            webpush=webpush,
        )
        try:
            return messaging.send(message, app=self._firebase_app)
        except ValueError as exc:
            raise NotificationTargetUnavailable("FCM_INVALID_ARGUMENT") from exc
        except exceptions.FirebaseError as exc:
            code = str(getattr(exc, "code", "FCM_DELIVERY_ERROR")).upper()
            if exc.__class__.__name__ in {
                "UnregisteredError",
                "SenderIdMismatchError",
            }:
                raise NotificationTargetUnavailable(code) from exc
            raise NotificationDeliveryError(code) from exc
