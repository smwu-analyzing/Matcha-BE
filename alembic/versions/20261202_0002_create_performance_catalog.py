"""Create venue and performance catalog tables.

Revision ID: 20261202_0002
Revises: 20261201_0001
Create Date: 2026-12-02 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

revision: str = "20261202_0002"
down_revision: str | Sequence[str] | None = "20261201_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "venues",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column(
            "location",
            Geography(
                geometry_type="POINT",
                srid=4326,
                spatial_index=False,
            ),
            nullable=False,
        ),
        sa.Column("kopis_venue_id", sa.String(length=50), nullable=True),
        sa.Column("default_exit_min", sa.Integer(), nullable=True),
        sa.Column("exit_time_config", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "default_exit_min IS NULL OR default_exit_min >= 0",
            name="ck_venues_default_exit_min_non_negative",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kopis_venue_id"),
    )
    op.create_index(
        "ix_venues_location",
        "venues",
        ["location"],
        unique=False,
        postgresql_using="gist",
    )

    op.create_table(
        "performances",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("venue_id", sa.BigInteger(), nullable=False),
        sa.Column("artist_name", sa.String(length=100), nullable=False),
        sa.Column("concert_name", sa.String(length=255), nullable=False),
        sa.Column("performance_type", sa.String(length=30), nullable=False),
        sa.Column("performance_date", sa.Date(), nullable=False),
        sa.Column(
            "scheduled_start_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column("official_runtime_min", sa.Integer(), nullable=True),
        sa.Column("show_sequence", sa.Integer(), nullable=True),
        sa.Column("kopis_id", sa.String(length=50), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "official_runtime_min IS NULL OR official_runtime_min > 0",
            name="ck_performances_runtime_positive",
        ),
        sa.CheckConstraint(
            "show_sequence IS NULL OR show_sequence > 0",
            name="ck_performances_sequence_positive",
        ),
        sa.ForeignKeyConstraint(
            ["venue_id"], ["venues.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "venue_id",
            "concert_name",
            "scheduled_start_at",
            name="uq_performances_venue_concert_start",
        ),
    )
    op.create_index(
        "ix_performances_artist_name",
        "performances",
        ["artist_name"],
        unique=False,
    )
    op.create_index(
        "ix_performances_performance_date",
        "performances",
        ["performance_date"],
        unique=False,
    )
    op.create_index(
        "ix_performances_status",
        "performances",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_performances_venue_id",
        "performances",
        ["venue_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_performances_venue_id", table_name="performances")
    op.drop_index("ix_performances_status", table_name="performances")
    op.drop_index("ix_performances_performance_date", table_name="performances")
    op.drop_index("ix_performances_artist_name", table_name="performances")
    op.drop_table("performances")
    op.drop_index(
        "ix_venues_location",
        table_name="venues",
        postgresql_using="gist",
    )
    op.drop_table("venues")
