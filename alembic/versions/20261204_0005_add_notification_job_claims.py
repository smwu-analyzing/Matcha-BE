"""Add notification dispatch claims.

Revision ID: 20261204_0005
Revises: 20261204_0004
Create Date: 2026-12-04 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261204_0005"
down_revision: str | Sequence[str] | None = "20261204_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_jobs",
        sa.Column(
            "claim_token",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "notification_jobs",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_notification_jobs_claimed_at",
        "notification_jobs",
        ["claimed_at"],
        unique=False,
    )
    op.drop_constraint(
        "ck_notification_jobs_status",
        "notification_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_notification_jobs_status",
        "notification_jobs",
        "status IN ('pending', 'retry', 'processing', 'sent', "
        "'cancelled', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_notification_jobs_status",
        "notification_jobs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_notification_jobs_status",
        "notification_jobs",
        "status IN ('pending', 'retry', 'sent', 'cancelled', 'failed')",
    )
    op.drop_index(
        "ix_notification_jobs_claimed_at",
        table_name="notification_jobs",
    )
    op.drop_column("notification_jobs", "claimed_at")
    op.drop_column("notification_jobs", "claim_token")
