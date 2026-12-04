from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.push_installation import PushInstallation
from app.schemas.push_installations import PushInstallationResponse


class FcmFidConflictError(Exception):
    pass


def _response(installation: PushInstallation) -> PushInstallationResponse:
    return PushInstallationResponse(
        installation_id=installation.installation_id,
        active=installation.active,
        created_at=installation.created_at,
        updated_at=installation.updated_at,
    )


def get_push_installation(
    db: Session, installation_id: UUID
) -> PushInstallationResponse | None:
    installation = db.scalar(
        select(PushInstallation).where(
            PushInstallation.installation_id == installation_id
        )
    )
    return _response(installation) if installation is not None else None


def register_push_installation(
    db: Session, *, installation_id: UUID, fid: str
) -> PushInstallationResponse:
    statement = (
        insert(PushInstallation)
        .values(installation_id=installation_id, fcm_fid=fid, active=True)
        .on_conflict_do_update(
            index_elements=[PushInstallation.installation_id],
            set_={
                "fcm_fid": fid,
                "active": True,
                "updated_at": func.now(),
            },
        )
        .returning(PushInstallation)
    )
    try:
        installation = db.scalars(statement).one()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise FcmFidConflictError from exc
    return _response(installation)


def deactivate_push_installation(
    db: Session, installation_id: UUID
) -> bool:
    result = db.execute(
        update(PushInstallation)
        .where(
            PushInstallation.installation_id == installation_id,
            PushInstallation.active.is_(True),
        )
        .values(active=False, updated_at=func.now())
    )
    db.commit()
    return bool(result.rowcount)
