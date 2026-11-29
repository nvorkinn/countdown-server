"""Add clip_kiosks, clip_rooms and clips: the tablets' voice and video clips, sent through Matrix.

Revision ID: 0050
Revises: 0049
Create Date: 2026-11-29 16:36:36.528598

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0050"
down_revision: str | Sequence[str] | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Keep each touchscreen's Matrix user, each pair's room, and each clip in its recipient's inbox."""
    op.create_table(
        "clip_kiosks",
        sa.Column("device_id", sa.String(), nullable=False),
        sa.Column("displayname", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("device_id"),
    )
    op.create_table(
        "clip_rooms",
        sa.Column("device_a", sa.String(), nullable=False),
        sa.Column("device_b", sa.String(), nullable=False),
        sa.Column("room_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("device_a", "device_b"),
    )
    op.create_table(
        "clips",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("sender_device_id", sa.String(), nullable=False),
        sa.Column("recipient_device_id", sa.String(), nullable=False),
        sa.Column("room_id", sa.String(), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("mxc", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.Column("heard_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("redacted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("clips", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_clips_mxc"), ["mxc"], unique=False)
        batch_op.create_index("ix_clips_recipient_sent", ["recipient_device_id", "sent_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_clips_sent_at"), ["sent_at"], unique=False)


def downgrade() -> None:
    """Drop the clips' tables. The homeserver keeps what it has; nothing would clean it up."""
    with op.batch_alter_table("clips", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_clips_sent_at"))
        batch_op.drop_index("ix_clips_recipient_sent")
        batch_op.drop_index(batch_op.f("ix_clips_mxc"))

    op.drop_table("clips")
    op.drop_table("clip_rooms")
    op.drop_table("clip_kiosks")
