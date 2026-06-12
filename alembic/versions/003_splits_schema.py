"""Splits schema — members, groups, expenses, settlements, invites

Revision ID: 003
Revises: 002
Create Date: 2026-05-08 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # split_members
    op.create_table(
        "split_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("avatar_char", sa.String(2), nullable=False),
        sa.Column("color_hex", sa.String(7), nullable=False),
        sa.Column("phone", sa.String(), nullable=True),
        sa.Column("is_self", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_split_members_user_id", "split_members", ["user_id"])

    # split_groups
    op.create_table(
        "split_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("emoji", sa.String(), nullable=False, server_default="👥"),
        sa.Column("color_hex", sa.String(7), nullable=False, server_default="#6366F1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_split_groups_user_id", "split_groups", ["user_id"])

    # group_memberships
    op.create_table(
        "group_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_members.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    op.create_index("ix_group_memberships_group_id", "group_memberships", ["group_id"])
    op.create_index("ix_group_memberships_member_id", "group_memberships", ["member_id"])
    op.create_unique_constraint(
        "uq_group_memberships_group_member", "group_memberships", ["group_id", "member_id"]
    )

    # split_expenses
    op.create_table(
        "split_expenses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column(
            "paid_by_member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_members.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "category",
            postgresql.ENUM(name="categoryenum", create_type=False),
            nullable=False,
        ),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_split_expenses_group_id", "split_expenses", ["group_id"])
    op.create_index("ix_split_expenses_user_id", "split_expenses", ["user_id"])
    op.create_index("ix_split_expenses_paid_by", "split_expenses", ["paid_by_member_id"])

    # expense_splits
    op.create_table(
        "expense_splits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "expense_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_expenses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_members.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("share_amount", sa.Integer(), nullable=False),
    )
    op.create_index("ix_expense_splits_expense_id", "expense_splits", ["expense_id"])
    op.create_index("ix_expense_splits_member_id", "expense_splits", ["member_id"])

    # split_settlements
    op.create_table(
        "split_settlements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_groups.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "from_member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_members.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "to_member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("split_members.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_split_settlements_user_id", "split_settlements", ["user_id"])
    op.create_index("ix_split_settlements_group_id", "split_settlements", ["group_id"])

    # split_invites
    op.create_table(
        "split_invites",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("invite_code", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_split_invites_invite_code", "split_invites", ["invite_code"], unique=True)


def downgrade() -> None:
    op.drop_table("split_invites")
    op.drop_table("split_settlements")
    op.drop_table("expense_splits")
    op.drop_table("split_expenses")
    op.drop_table("group_memberships")
    op.drop_table("split_groups")
    op.drop_table("split_members")
