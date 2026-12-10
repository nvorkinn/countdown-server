"""Add devices.wizard_tag: the release tag of the app a touchscreen ran when it was paired, for its phone wizard.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-10 12:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0052"
down_revision: str | Sequence[str] | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the column, empty: no touchscreen paired so far said which version it runs."""
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("wizard_tag", sa.String(), nullable=True))


def downgrade() -> None:
    """Drop the column."""
    with op.batch_alter_table("devices") as batch:
        batch.drop_column("wizard_tag")
