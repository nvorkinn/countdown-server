"""Add nrk_sessions, and device_config's podcasts_enabled and podcasts_pinned.

Revision ID: 0049
Revises: 0048
Create Date: 2026-11-28 18:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0049"
down_revision: str | Sequence[str] | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Keep an account's NRK session, and a touchscreen's Podcasts tab: on, with nothing pinned."""
    op.create_table(
        "nrk_sessions",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("nrk_user_id", sa.String(), nullable=False),
        sa.Column("cookie_encrypted", sa.String(), nullable=False),
        sa.Column("access_token_encrypted", sa.String(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
    )
    with op.batch_alter_table("device_config") as batch:
        batch.add_column(sa.Column("podcasts_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")))
        batch.add_column(sa.Column("podcasts_pinned", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))


def downgrade() -> None:
    """Drop the podcasts columns and nrk_sessions."""
    with op.batch_alter_table("device_config") as batch:
        batch.drop_column("podcasts_pinned")
        batch.drop_column("podcasts_enabled")
    op.drop_table("nrk_sessions")
