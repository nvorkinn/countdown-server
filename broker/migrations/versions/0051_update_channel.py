"""Add devices.update_channel: which releases a touchscreen's updater installs, stable or beta.

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-08 12:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0051"
down_revision: str | Sequence[str] | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the column, stable, which every device already registered is on: only an admin moves one to beta."""
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("update_channel", sa.String(), nullable=False, server_default=sa.text("'stable'")))


def downgrade() -> None:
    """Drop the column."""
    with op.batch_alter_table("devices") as batch:
        batch.drop_column("update_channel")
