from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PerformanceAIInput(Base):
    __tablename__ = "performance_ai_inputs"
    __table_args__ = (
        CheckConstraint(
            "concert_type IN ('concert', 'fancon', 'fanmeeting')",
            name="ck_performance_ai_inputs_concert_type",
        ),
        CheckConstraint(
            "tour_show_sequence > 0 AND tour_show_total >= tour_show_sequence",
            name="ck_performance_ai_inputs_tour_sequence",
        ),
        CheckConstraint(
            "is_final_show = (tour_show_sequence = tour_show_total)",
            name="ck_performance_ai_inputs_final_show",
        ),
    )

    performance_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("performances.id", ondelete="CASCADE"),
        primary_key=True,
    )
    artist: Mapped[str] = mapped_column(String(100), nullable=False)
    artist_source: Mapped[str] = mapped_column(String(20), nullable=False)
    tour_name: Mapped[str] = mapped_column(String(255), nullable=False)
    tour_name_source: Mapped[str] = mapped_column(String(20), nullable=False)
    concert_type: Mapped[str] = mapped_column(String(20), nullable=False)
    tour_show_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    tour_show_total: Mapped[int] = mapped_column(Integer, nullable=False)
    is_final_show: Mapped[bool] = mapped_column(Boolean, nullable=False)
    schedule_text: Mapped[str] = mapped_column(Text, nullable=False)
    kopis_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
