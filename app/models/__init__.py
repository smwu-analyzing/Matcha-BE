"""Import SQLAlchemy models here so Alembic can discover their metadata."""

from app.models.data_source_record import DataSourceRecord
from app.models.notification_job import NotificationJob
from app.models.notification_preference import NotificationPreference
from app.models.performance import Performance
from app.models.performance_ai_input import PerformanceAIInput
from app.models.push_installation import PushInstallation
from app.models.venue import Venue

__all__ = [
    "DataSourceRecord",
    "NotificationJob",
    "NotificationPreference",
    "Performance",
    "PerformanceAIInput",
    "PushInstallation",
    "Venue",
]
