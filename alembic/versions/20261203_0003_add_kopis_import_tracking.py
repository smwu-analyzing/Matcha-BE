"""Add KOPIS import tracking.

Revision ID: 20261203_0003
Revises: 20261202_0002
Create Date: 2026-12-03 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261203_0003"
down_revision: str | Sequence[str] | None = "20261202_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "performances",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "performances",
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_performances_kopis_start",
        "performances",
        ["kopis_id", "scheduled_start_at"],
        unique=True,
        postgresql_where=sa.text("kopis_id IS NOT NULL"),
    )

    op.create_table(
        "data_source_records",
        sa.Column("id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("resource_type", sa.String(length=30), nullable=False),
        sa.Column("external_id", sa.String(length=100), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("raw_payload", postgresql.JSONB(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source",
            "resource_type",
            "external_id",
            name="uq_data_source_records_resource",
        ),
    )
    op.create_index(
        "ix_data_source_records_fetched_at",
        "data_source_records",
        ["fetched_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_data_source_records_fetched_at",
        table_name="data_source_records",
    )
    op.drop_table("data_source_records")
    op.drop_index(
        "uq_performances_kopis_start",
        table_name="performances",
    )
    op.drop_column("performances", "last_synced_at")
    op.drop_column("performances", "updated_at")
