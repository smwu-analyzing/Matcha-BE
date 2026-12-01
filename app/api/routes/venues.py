from fastapi import APIRouter, Depends, status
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
    responses={status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}},
    summary="공연장 상세 조회",
)
def read_venue(venue_id: int, db: Session = Depends(get_db)) -> VenueDetailResponse:
    venue = get_venue(db, venue_id)
    if venue is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연장을 찾을 수 없습니다.",
            details={"resource": "venue", "id": venue_id},
        )
    return venue
