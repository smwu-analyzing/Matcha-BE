from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.health import HealthResponse

router = APIRouter()


@router.get(
    "",
    response_model=HealthResponse,
    summary="서비스 상태 확인",
    description=(
        "애플리케이션이 데이터베이스에 경량 쿼리를 실행해 "
        "서비스 준비 상태를 확인합니다."
    ),
    response_description="애플리케이션과 데이터베이스의 정상 상태",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "description": "데이터베이스에 연결할 수 없음"
        }
    },
)
def health(db: Session = Depends(get_db)) -> HealthResponse:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc

    return HealthResponse(status="ok", database="ok")
