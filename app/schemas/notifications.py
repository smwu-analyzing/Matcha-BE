from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NotificationPreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exit_notification_enabled: bool = Field(
        default=True,
        description="권장 퇴장 시각을 기준으로 한 퇴장 알림 활성화 여부"
    )
    last_train_risk_notification_enabled: bool = Field(
        default=True,
        description=(
            "관람을 이어가면 막차를 놓칠 위험이 있을 때 보내는 알림 활성화 여부"
        ),
    )
    advance_minutes: Literal[5, 10, 20] = Field(
        default=10,
        description="기준 시각보다 몇 분 전에 알림을 받을지 선택"
    )


class NotificationPreferenceResponse(NotificationPreferenceUpdate):
    installation_id: UUID
    created_at: datetime
    updated_at: datetime
