"""Unique partial index: one is_self=true member per user

Revision ID: 004
Revises: 003
Create Date: 2026-05-09 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Remove duplicate self-members keeping only the oldest one per user
    op.execute("""
        DELETE FROM split_members
        WHERE is_self = true
          AND id NOT IN (
            SELECT DISTINCT ON (user_id) id
            FROM split_members
            WHERE is_self = true
            ORDER BY user_id, created_at ASC
          )
    """)

    # Partial unique index: enforce at most one is_self row per user
    op.execute("""
        CREATE UNIQUE INDEX uq_split_members_self_per_user
        ON split_members (user_id)
        WHERE is_self = true
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_split_members_self_per_user")
