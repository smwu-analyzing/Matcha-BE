from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.schemas.exit_recommendations import (
    LastTrainResponse,
    ReturnRouteLegResponse,
)
from app.schemas.routes import RouteDestinationRequest


class NotificationPreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exit_notification_enabled: bool = Field(
        default=True,
        description="AI 예상 또는 권장 퇴장 시각을 기준으로 한 알림 활성화 여부"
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


class PerformanceExitNotificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation_id: UUID = Field(description="브라우저 설치 UUID")
    click_url: HttpUrl | None = Field(
        default=None,
        description="알림 클릭 시 이동할 HTTPS 주소",
    )

    @field_validator("click_url")
    @classmethod
    def require_https_click_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is not None and value.scheme != "https":
            raise ValueError("알림 클릭 주소는 HTTPS를 사용해야 합니다.")
        return value


class PerformanceExitNotificationResponse(BaseModel):
    notification_id: UUID
    performance_id: int
    installation_id: UUID
    notification_type: Literal["exit"] = "exit"
    reference_at: datetime = Field(description="AI가 계산한 예상 퇴장 시각")
    scheduled_at: datetime = Field(description="사전 알림 설정을 적용한 실제 발송 시각")
    status: Literal[
        "pending", "retry", "processing", "sent", "cancelled", "failed"
    ]


class PerformanceLastTrainRiskNotificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation_id: UUID = Field(description="브라우저 설치 UUID")
    destination: RouteDestinationRequest
    click_url: HttpUrl | None = Field(
        default=None,
        description="알림 클릭 시 이동할 HTTPS 주소",
    )

    @field_validator("click_url")
    @classmethod
    def require_https_click_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is not None and value.scheme != "https":
            raise ValueError("알림 클릭 주소는 HTTPS를 사용해야 합니다.")
        return value


class PerformanceLastTrainRiskNotificationResponse(BaseModel):
    notification_id: UUID | None = None
    performance_id: int
    installation_id: UUID
    notification_type: Literal["last_train_risk"] = "last_train_risk"
    scheduled: bool
    reference_at: datetime | None = Field(
        default=None,
        description="막차 탑승을 위해 공연장을 나서야 하는 위험 기준 시각",
    )
    scheduled_at: datetime | None = Field(
        default=None,
        description="사전 알림 설정을 적용한 실제 발송 시각",
    )
    status: Literal[
        "pending", "retry", "processing", "sent", "cancelled", "failed"
    ] | None = None
    destination: RouteDestinationRequest
    risk: Literal["safe", "caution", "warn", "danger"]
    latest_leave_at: datetime
    recommended_exit_at: datetime
    last_train: LastTrainResponse
    route: list[ReturnRouteLegResponse]
