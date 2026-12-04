from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class NotificationPreferenceUpdate(BaseModel):
    exit_notification_enabled: bool = Field(
        default=True,
        description="권장 퇴장 시각을 기준으로 한 퇴장 알림 활성화 여부"
    )
    concert_end_notification_enabled: bool = Field(
        default=True,
        description="예상 공연 종료 시각을 기준으로 한 공연 종료 알림 활성화 여부"
    )
    advance_minutes: Literal[5, 10, 20] = Field(
        default=10,
        description="기준 시각보다 몇 분 전에 알림을 받을지 선택"
    )


class NotificationPreferenceResponse(NotificationPreferenceUpdate):
    installation_id: UUID
    created_at: datetime
    updated_at: datetime
