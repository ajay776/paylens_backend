"""Initial schema

Revision ID: 001
Revises:
Create Date: 2025-01-01 00:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create enum types via raw DDL — op.create_table would try to create them
    # again when it encounters sa.Enum columns, so we use create_type=False there
    # and manage the types manually here.
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE categoryenum AS ENUM ('food', 'shopping', 'recharge', 'travel', 'transfer', 'bills', 'others');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            CREATE TYPE importstatus AS ENUM ('PROCESSING', 'DONE', 'FAILED');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)

    # users table
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("google_id", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("drive_folder_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_google_id", "users", ["google_id"], unique=True)

    # transactions table — create_type=False prevents SQLAlchemy from issuing
    # a second CREATE TYPE for the enum columns we already created above.
    op.create_table(
        "transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merchant_name", sa.String(), nullable=False),
        sa.Column("merchant_sub", sa.String(), nullable=False, server_default=""),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("is_sent", sa.Boolean(), nullable=False),
        sa.Column("category", postgresql.ENUM(name="categoryenum", create_type=False), nullable=False),
        sa.Column("upi_ref", sa.String(), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_categorized_by_ai", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_transactions_user_id", "transactions", ["user_id"])
    op.create_index("ix_transactions_date", "transactions", ["transaction_date"])
    op.create_index("ix_transactions_upi_ref", "transactions", ["upi_ref"])
    op.create_index("ix_transactions_category", "transactions", ["category"])

    # pdf_imports table
    op.create_table(
        "pdf_imports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(), nullable=False),
        sa.Column("drive_file_id", sa.String(), nullable=True),
        sa.Column("status", postgresql.ENUM(name="importstatus", create_type=False), nullable=False),
        sa.Column("total_transactions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pdf_imports_user_id", "pdf_imports", ["user_id"])


def downgrade() -> None:
    op.drop_table("pdf_imports")
    op.drop_table("transactions")
    op.drop_table("users")

    op.execute("DROP TYPE IF EXISTS categoryenum")
    op.execute("DROP TYPE IF EXISTS importstatus")
