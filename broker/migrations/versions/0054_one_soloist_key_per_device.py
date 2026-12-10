"""Keep one Soloist API key for each touchscreen, its owner's, not one for each of its people.

soloist_keys was keyed by touchscreen and person (0043), each person saving theirs with a code from soloist_codes. A
touchscreen now has one key, which its owner pastes in the phone wizard, so the table is keyed by touchscreen alone and
the codes go. Of a touchscreen's keys the newest is kept: the table has no time of saving, so that is the row inserted
last (the highest rowid). Its setup's `spotify` step now ends when the touchscreen reports its Spotify sign-in done
(touchscreen_setups.spotify_signed_in), where it ended when the touchscreen asked for a key code: a setup already past
it (its touchscreen has a key or asked for a code, its Soloist has signed in, or it finished) is marked so.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-10 18:00:00.000000

"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0054"
down_revision: str | Sequence[str] | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Alembic looks these up by name, so export them rather than leave them looking unused.
__all__ = ["branch_labels", "depends_on", "down_revision", "downgrade", "revision", "upgrade"]


def upgrade() -> None:
    """Mark the setups past Spotify, then key the keys by touchscreen alone, keeping the newest, and drop the codes."""
    with op.batch_alter_table("touchscreen_setups") as batch:
        batch.add_column(sa.Column("spotify_signed_in", sa.Boolean(), nullable=False, server_default=sa.text("0")))
    op.execute(
        "UPDATE touchscreen_setups SET spotify_signed_in = 1"
        " WHERE finished_at IS NOT NULL OR soloist_signed_in = 1"
        " OR device_id IN (SELECT device_id FROM soloist_keys)"
        " OR device_id IN (SELECT device_id FROM soloist_codes)"
    )
    op.create_table(
        "soloist_keys_new",
        sa.Column("device_id", sa.String(), sa.ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key_encrypted", sa.String(), nullable=False),
    )
    op.execute(
        "INSERT INTO soloist_keys_new (device_id, key_encrypted)"
        " SELECT device_id, key_encrypted FROM soloist_keys"
        " WHERE rowid IN (SELECT MAX(rowid) FROM soloist_keys GROUP BY device_id)"
    )
    op.drop_table("soloist_keys")
    op.rename_table("soloist_keys_new", "soloist_keys")
    op.drop_index("ix_soloist_codes_device_id", table_name="soloist_codes")
    op.drop_table("soloist_codes")


def downgrade() -> None:
    """Put back the keys by touchscreen and person, empty, and their codes; drop the setups' Spotify sign-in.

    A key isn't anyone's in particular any more, so none can be put back as a person's: they are pasted again.
    """
    op.drop_table("soloist_keys")
    op.create_table(
        "soloist_keys",
        sa.Column("device_id", sa.String(), sa.ForeignKey("devices.device_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("person", sa.String(), primary_key=True),
        sa.Column("key_encrypted", sa.String(), nullable=False),
    )
    op.create_table(
        "soloist_codes",
        sa.Column("code", sa.String(), primary_key=True),
        sa.Column("device_id", sa.String(), sa.ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False),
        sa.Column("person", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_soloist_codes_device_id", "soloist_codes", ["device_id"])
    with op.batch_alter_table("touchscreen_setups") as batch:
        batch.drop_column("spotify_signed_in")
