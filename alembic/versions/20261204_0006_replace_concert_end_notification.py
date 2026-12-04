"""Replace concert-end notifications with last-train-risk notifications.

Revision ID: 20261204_0006
Revises: 20261204_0005
Create Date: 2026-12-04 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261204_0006"
down_revision: str | Sequence[str] | None = "20261204_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "notification_preferences",
        "concert_end_notification_enabled",
        new_column_name="last_train_risk_notification_enabled",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        existing_server_default=sa.text("true"),
    )
    op.drop_constraint(
        "ck_notification_jobs_type",
        "notification_jobs",
        type_="check",
    )
    op.execute(
        sa.text(
            "UPDATE notification_jobs "
            "SET notification_type = 'last_train_risk' "
            "WHERE notification_type = 'concert_end'"
        )
    )
    op.create_check_constraint(
        "ck_notification_jobs_type",
        "notification_jobs",
        "notification_type IN ('exit', 'last_train_risk')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_notification_jobs_type",
        "notification_jobs",
        type_="check",
    )
    op.execute(
        sa.text(
            "UPDATE notification_jobs "
            "SET notification_type = 'concert_end' "
            "WHERE notification_type = 'last_train_risk'"
        )
    )
    op.create_check_constraint(
        "ck_notification_jobs_type",
        "notification_jobs",
        "notification_type IN ('exit', 'concert_end')",
    )
    op.alter_column(
        "notification_preferences",
        "last_train_risk_notification_enabled",
        new_column_name="concert_end_notification_enabled",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        existing_server_default=sa.text("true"),
    )
