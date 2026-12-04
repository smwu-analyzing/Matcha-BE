from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class PushInstallationRegister(BaseModel):
    fid: str = Field(
        min_length=10,
        max_length=200,
        description="Firebase 클라이언트에서 발급받은 FCM Installation ID",
    )

    @field_validator("fid")
    @classmethod
    def validate_fid(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or any(character.isspace() for character in normalized):
            raise ValueError("FID에는 공백을 포함할 수 없습니다.")
        return normalized


class PushInstallationResponse(BaseModel):
    installation_id: UUID
    active: bool
    created_at: datetime
    updated_at: datetime
