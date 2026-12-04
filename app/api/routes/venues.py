from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.catalog import VenueDetailResponse
from app.schemas.error import ErrorResponse
from app.services.catalog import get_venue

router = APIRouter()


@router.get(
    "/{venue_id}",
    response_model=VenueDetailResponse,
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "해당 내부 공연장을 찾을 수 없음",
        }
    },
    summary="공연장 상세 조회",
    description=(
        "내부 식별자로 공연장 주소, 좌표, KOPIS 식별자와 기본 퇴장 소요시간을 "
        "조회합니다. 내부 퇴장 설정 원문은 반환하지 않습니다."
    ),
    response_description="공연장 상세 정보",
)
def read_venue(
    venue_id: Annotated[int, Path(description="내부 공연장 식별자")],
    db: Session = Depends(get_db),
) -> VenueDetailResponse:
    venue = get_venue(db, venue_id)
    if venue is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연장을 찾을 수 없습니다.",
            details={"resource": "venue", "id": venue_id},
        )
    return venue
