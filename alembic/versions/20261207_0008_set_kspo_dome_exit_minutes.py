"""Set KSPO DOME default exit minutes.

Revision ID: 20261207_0008
Revises: 20261207_0007
Create Date: 2026-12-07 00:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261207_0008"
down_revision: str | Sequence[str] | None = "20261207_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE venues SET default_exit_min = 10 "
        "WHERE kopis_venue_id = 'FC001247' AND default_exit_min IS NULL"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE venues SET default_exit_min = NULL "
        "WHERE kopis_venue_id = 'FC001247' AND default_exit_min = 10"
    )
