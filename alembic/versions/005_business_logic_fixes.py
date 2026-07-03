"""Business logic fixes: UPI dedup constraint, import content hash, settlement cascade

Revision ID: 005
Revises: 004
Create Date: 2026-07-03 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── B9: dedupe existing transactions on (user_id, upi_ref), keep the earliest ──
    op.execute("""
        DELETE FROM transactions
        WHERE upi_ref IS NOT NULL
          AND id NOT IN (
            SELECT DISTINCT ON (user_id, upi_ref) id
            FROM transactions
            WHERE upi_ref IS NOT NULL
            ORDER BY user_id, upi_ref, created_at ASC
          )
    """)

    # Partial unique index as a backstop against duplicate imports racing
    op.execute("""
        CREATE UNIQUE INDEX uq_transactions_user_upi_ref
        ON transactions (user_id, upi_ref)
        WHERE upi_ref IS NOT NULL
    """)

    # ── B8: content hash for whole-statement duplicate detection ──
    op.add_column("pdf_imports", sa.Column("content_hash", sa.String(64), nullable=True))
    op.create_index("ix_pdf_imports_user_content_hash", "pdf_imports", ["user_id", "content_hash"])

    # ── B7: settlements die with their group (was SET NULL, orphaning them as global) ──
    op.drop_constraint("split_settlements_group_id_fkey", "split_settlements", type_="foreignkey")
    op.create_foreign_key(
        "split_settlements_group_id_fkey",
        "split_settlements",
        "split_groups",
        ["group_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("split_settlements_group_id_fkey", "split_settlements", type_="foreignkey")
    op.create_foreign_key(
        "split_settlements_group_id_fkey",
        "split_settlements",
        "split_groups",
        ["group_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_index("ix_pdf_imports_user_content_hash", table_name="pdf_imports")
    op.drop_column("pdf_imports", "content_hash")
    op.execute("DROP INDEX IF EXISTS uq_transactions_user_upi_ref")
