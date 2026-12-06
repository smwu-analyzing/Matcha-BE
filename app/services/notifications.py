from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.notification_preference import NotificationPreference
from app.schemas.notifications import (
    NotificationPreferenceResponse,
    NotificationPreferenceUpdate,
)


def _response(
    preference: NotificationPreference,
) -> NotificationPreferenceResponse:
    return NotificationPreferenceResponse(
        installation_id=preference.installation_id,
        exit_notification_enabled=preference.exit_notification_enabled,
        last_train_risk_notification_enabled=(
            preference.last_train_risk_notification_enabled
        ),
        advance_minutes=preference.advance_minutes,
        created_at=preference.created_at,
        updated_at=preference.updated_at,
    )


def get_notification_preference(
    db: Session, installation_id: UUID
) -> NotificationPreferenceResponse | None:
    preference = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.installation_id == installation_id
        )
    )
    return _response(preference) if preference is not None else None


def upsert_notification_preference(
    db: Session,
    *,
    installation_id: UUID,
    update: NotificationPreferenceUpdate,
) -> NotificationPreferenceResponse:
    values = update.model_dump()
    statement = (
        insert(NotificationPreference)
        .values(installation_id=installation_id, **values)
        .on_conflict_do_update(
            index_elements=[NotificationPreference.installation_id],
            set_={
                **values,
                "updated_at": func.now(),
            },
        )
        .returning(NotificationPreference)
    )
    preference = db.scalars(statement).one()
    db.commit()
    return _response(preference)
