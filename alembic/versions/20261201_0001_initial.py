"""Create the initial database baseline.

Revision ID: 20261201_0001
Revises:
Create Date: 2026-12-01 00:00:00
"""

from collections.abc import Sequence

revision: str = "20261201_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Establish an empty baseline for future domain migrations."""


def downgrade() -> None:
    """Remove the empty baseline."""
