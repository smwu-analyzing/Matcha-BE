"""Create server-resolved AI inputs for performances.

Revision ID: 20261207_0007
Revises: 20261204_0006
Create Date: 2026-12-07 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0007"
down_revision: str | Sequence[str] | None = "20261204_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "performance_ai_inputs",
        sa.Column("performance_id", sa.BigInteger(), nullable=False),
        sa.Column("artist", sa.String(length=100), nullable=False),
        sa.Column("artist_source", sa.String(length=20), nullable=False),
        sa.Column("tour_name", sa.String(length=255), nullable=False),
        sa.Column("tour_name_source", sa.String(length=20), nullable=False),
        sa.Column("concert_type", sa.String(length=20), nullable=False),
        sa.Column("tour_show_sequence", sa.Integer(), nullable=False),
        sa.Column("tour_show_total", sa.Integer(), nullable=False),
        sa.Column("is_final_show", sa.Boolean(), nullable=False),
        sa.Column("schedule_text", sa.Text(), nullable=False),
        sa.Column("kopis_synced_at", sa.DateTime(timezone=True), nullable=False),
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
            "concert_type IN ('concert', 'fancon', 'fanmeeting')",
            name="ck_performance_ai_inputs_concert_type",
        ),
        sa.CheckConstraint(
            "tour_show_sequence > 0 AND tour_show_total >= tour_show_sequence",
            name="ck_performance_ai_inputs_tour_sequence",
        ),
        sa.CheckConstraint(
            "is_final_show = (tour_show_sequence = tour_show_total)",
            name="ck_performance_ai_inputs_final_show",
        ),
        sa.ForeignKeyConstraint(
            ["performance_id"],
            ["performances.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("performance_id"),
    )


def downgrade() -> None:
    op.drop_table("performance_ai_inputs")
