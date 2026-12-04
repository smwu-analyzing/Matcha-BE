from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.error import ErrorResponse
from app.schemas.notifications import (
    NotificationPreferenceResponse,
    NotificationPreferenceUpdate,
)
from app.services.notifications import (
    get_notification_preference,
    upsert_notification_preference,
)

router = APIRouter()


@router.get(
    "/{installation_id}",
    response_model=NotificationPreferenceResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "해당 브라우저 설치의 알림 설정이 없음",
        }
    },
    summary="알림 설정 조회",
    description=(
        "로그인 기능이 없는 MVP에서 브라우저가 생성해 보관하는 UUID로 "
        "퇴장·막차 위험 알림 설정을 조회합니다."
    ),
    response_description="브라우저 설치별 알림 설정",
)
def read_notification_preference(
    installation_id: Annotated[
        UUID, Path(description="브라우저가 최초 실행 시 생성한 설치 UUID")
    ],
    db: Session = Depends(get_db),
) -> NotificationPreferenceResponse:
    preference = get_notification_preference(db, installation_id)
    if preference is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="NOTIFICATION_PREFERENCE_NOT_FOUND",
            message="저장된 알림 설정을 찾을 수 없습니다.",
            details={"installation_id": str(installation_id)},
        )
    return preference


@router.put(
    "/{installation_id}",
    response_model=NotificationPreferenceResponse,
    summary="알림 설정 저장",
    description=(
        "브라우저 설치별 알림 설정을 생성하거나 전체 값을 갱신합니다. "
        "UI에서 지원하는 사전 알림 시간은 5분, 10분, 20분입니다."
    ),
    response_description="저장된 최신 알림 설정",
)
def save_notification_preference(
    installation_id: Annotated[
        UUID, Path(description="브라우저가 최초 실행 시 생성한 설치 UUID")
    ],
    request: NotificationPreferenceUpdate,
    db: Session = Depends(get_db),
) -> NotificationPreferenceResponse:
    return upsert_notification_preference(
        db,
        installation_id=installation_id,
        update=request,
    )
