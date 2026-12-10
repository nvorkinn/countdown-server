"""Add pending_pairings.wizard_tag: the release tag a sign-up's link named, held until the touchscreen is theirs.

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-10 13:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0053"
down_revision: str | Sequence[str] | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the column, empty: a sign-up under way named no version, so its touchscreen is paired without one."""
    with op.batch_alter_table("pending_pairings") as batch:
        batch.add_column(sa.Column("wizard_tag", sa.String(), nullable=True))


def downgrade() -> None:
    """Drop the column."""
    with op.batch_alter_table("pending_pairings") as batch:
        batch.drop_column("wizard_tag")
