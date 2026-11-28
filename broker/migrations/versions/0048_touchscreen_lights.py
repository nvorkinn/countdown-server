"""Add device_config.lights: the Home Assistant lights a touchscreen may control.

Revision ID: 0048
Revises: 0047
Create Date: 2026-11-28 17:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0048"
down_revision: str | Sequence[str] | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the lights, none for every device there is: no light controls, as before."""
    with op.batch_alter_table("device_config") as batch:
        batch.add_column(sa.Column("lights", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    """Drop the lights."""
    with op.batch_alter_table("device_config") as batch:
        batch.drop_column("lights")
