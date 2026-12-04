from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Performance(Base):
    __tablename__ = "performances"
    __table_args__ = (
        CheckConstraint(
            "official_runtime_min IS NULL OR official_runtime_min > 0",
            name="ck_performances_runtime_positive",
        ),
        CheckConstraint(
            "show_sequence IS NULL OR show_sequence > 0",
            name="ck_performances_sequence_positive",
        ),
        UniqueConstraint(
            "venue_id",
            "concert_name",
            "scheduled_start_at",
            name="uq_performances_venue_concert_start",
        ),
        Index("ix_performances_artist_name", "artist_name"),
        Index("ix_performances_performance_date", "performance_date"),
        Index("ix_performances_status", "status"),
        Index(
            "uq_performances_kopis_start",
            "kopis_id",
            "scheduled_start_at",
            unique=True,
            postgresql_where=text("kopis_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    venue_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("venues.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    artist_name: Mapped[str] = mapped_column(String(100), nullable=False)
    concert_name: Mapped[str] = mapped_column(String(255), nullable=False)
    performance_type: Mapped[str] = mapped_column(String(30), nullable=False)
    performance_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_start_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    official_runtime_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    show_sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kopis_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    venue: Mapped[Venue] = relationship(back_populates="performances")
