"""Add device_config.bikes: a touchscreen's bike share, whether it shows and the position it's around.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-11 12:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0056"
down_revision: str | Sequence[str] | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the bike share, none for every device there is: off, as before."""
    with op.batch_alter_table("device_config") as batch:
        batch.add_column(sa.Column("bikes", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    """Drop the bike share."""
    with op.batch_alter_table("device_config") as batch:
        batch.drop_column("bikes")
