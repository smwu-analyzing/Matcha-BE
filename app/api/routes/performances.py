from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.exceptions import APIError
from app.db.session import get_db
from app.schemas.catalog import PerformanceListResponse, PerformanceResponse
from app.schemas.error import ErrorResponse
from app.services.catalog import get_performance, list_performances

router = APIRouter()


@router.get("", response_model=PerformanceListResponse, summary="공연 회차 목록 조회")
def read_performances(
    artist_name: str | None = Query(default=None, min_length=1, max_length=100),
    date_from: date | None = None,
    date_to: date | None = None,
    performance_status: str | None = Query(
        default=None, alias="status", min_length=1, max_length=20
    ),
    db: Session = Depends(get_db),
) -> PerformanceListResponse:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DATE_RANGE",
            message="date_from은 date_to보다 늦을 수 없습니다.",
            details={
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
            },
        )

    return list_performances(
        db,
        artist_name=artist_name,
        date_from=date_from,
        date_to=date_to,
        performance_status=performance_status,
    )


@router.get(
    "/{performance_id}",
    response_model=PerformanceResponse,
    responses={status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}},
    summary="공연 회차 상세 조회",
)
def read_performance(
    performance_id: int,
    db: Session = Depends(get_db),
) -> PerformanceResponse:
    performance = get_performance(db, performance_id)
    if performance is None:
        raise APIError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="RESOURCE_NOT_FOUND",
            message="공연 회차를 찾을 수 없습니다.",
            details={"resource": "performance", "id": performance_id},
        )
    return performance
