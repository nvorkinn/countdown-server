"""Keep whether a Spotify sign-in is for someone new to the touchscreen (spotify_sign_ins.someone_new).

The phone is then sent through Spotify's sign-out on its way there, so Spotify asks who is signing in.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-10 06:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0055"
down_revision: str | Sequence[str] | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Add the column; a sign-in already open is no one new's."""
    with op.batch_alter_table("spotify_sign_ins") as batch:
        batch.add_column(sa.Column("someone_new", sa.Boolean(), nullable=False, server_default=sa.text("0")))


def downgrade() -> None:
    """Drop the column."""
    with op.batch_alter_table("spotify_sign_ins") as batch:
        batch.drop_column("someone_new")
