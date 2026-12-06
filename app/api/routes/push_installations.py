from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.error import ErrorResponse
from app.schemas.push_installations import (
    PushInstallationRegister,
    PushInstallationResponse,
)
from app.services.push_installations import (
    FcmFidConflictError,
    deactivate_push_installation,
    get_push_installation,
    register_push_installation,
)

router = APIRouter()


@router.get(
    "/{installation_id}",
    response_model=PushInstallationResponse,
    responses={status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}},
    summary="FCM 설치 등록 상태 조회",
)
def read_push_installation(
    installation_id: Annotated[UUID, Path(description="브라우저 설치 UUID")],
    db: Session = Depends(get_db),
) -> PushInstallationResponse:
    installation = get_push_installation(db, installation_id)
    if installation is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="PUSH_INSTALLATION_NOT_FOUND",
            message="등록된 푸시 설치 정보를 찾을 수 없습니다.",
            details={"installation_id": str(installation_id)},
        )
    return installation


@router.put(
    "/{installation_id}",
    response_model=PushInstallationResponse,
    responses={status.HTTP_409_CONFLICT: {"model": ErrorResponse}},
    summary="FCM 설치 등록",
    description=(
        "브라우저 설치 UUID와 Firebase Installation ID를 연결합니다. "
        "FID는 응답이나 애플리케이션 로그에 반환하지 않습니다."
    ),
)
def save_push_installation(
    installation_id: Annotated[UUID, Path(description="브라우저 설치 UUID")],
    request: PushInstallationRegister,
    db: Session = Depends(get_db),
) -> PushInstallationResponse:
    try:
        return register_push_installation(
            db, installation_id=installation_id, fid=request.fid
        )
    except FcmFidConflictError as exc:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="FCM_FID_ALREADY_REGISTERED",
            message="해당 FCM 설치 식별자는 이미 등록되어 있습니다.",
        ) from exc


@router.delete(
    "/{installation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}},
    summary="FCM 설치 등록 해제",
)
def delete_push_installation(
    installation_id: Annotated[UUID, Path(description="브라우저 설치 UUID")],
    db: Session = Depends(get_db),
) -> Response:
    if not deactivate_push_installation(db, installation_id):
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="PUSH_INSTALLATION_NOT_FOUND",
            message="활성화된 푸시 설치 정보를 찾을 수 없습니다.",
            details={"installation_id": str(installation_id)},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
