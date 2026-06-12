import uuid
from datetime import datetime, date, timezone
from sqlalchemy import String, Boolean, DateTime, Integer, ForeignKey, Date
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base
from app.models.transaction import CategoryEnum


class SplitMember(Base):
    """A person in the user's splits universe — either themselves (is_self=True) or a friend."""

    __tablename__ = "split_members"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    avatar_char: Mapped[str] = mapped_column(String(2), nullable=False)  # 1-2 chars (emoji/letter)
    color_hex: Mapped[str] = mapped_column(String(7), nullable=False)
    phone: Mapped[str | None] = mapped_column(String, nullable=True)
    is_self: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SplitGroup(Base):
    __tablename__ = "split_groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    emoji: Mapped[str] = mapped_column(String, nullable=False, default="👥")
    color_hex: Mapped[str] = mapped_column(String(7), nullable=False, default="#6366F1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    memberships: Mapped[list["GroupMembership"]] = relationship(
        "GroupMembership", back_populates="group", lazy="noload", cascade="all, delete-orphan"
    )
    expenses: Mapped[list["SplitExpense"]] = relationship(
        "SplitExpense", back_populates="group", lazy="noload", cascade="all, delete-orphan"
    )


class GroupMembership(Base):
    __tablename__ = "group_memberships"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_groups.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_members.id", ondelete="CASCADE"), nullable=False
    )

    group: Mapped["SplitGroup"] = relationship("SplitGroup", back_populates="memberships")
    member: Mapped["SplitMember"] = relationship("SplitMember", lazy="noload")


class SplitExpense(Base):
    __tablename__ = "split_expenses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_groups.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    description: Mapped[str] = mapped_column(String, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_by_member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_members.id", ondelete="RESTRICT"), nullable=False
    )
    category: Mapped[CategoryEnum] = mapped_column(
        SAEnum(CategoryEnum, name="categoryenum", create_type=False),
        nullable=False,
        default=CategoryEnum.food,
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    group: Mapped["SplitGroup"] = relationship("SplitGroup", back_populates="expenses")
    paid_by: Mapped["SplitMember"] = relationship(
        "SplitMember", foreign_keys=[paid_by_member_id], lazy="noload"
    )
    splits: Mapped[list["ExpenseSplit"]] = relationship(
        "ExpenseSplit", back_populates="expense", lazy="noload", cascade="all, delete-orphan"
    )


class ExpenseSplit(Base):
    __tablename__ = "expense_splits"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_expenses.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_members.id", ondelete="CASCADE"), nullable=False
    )
    share_amount: Mapped[int] = mapped_column(Integer, nullable=False)

    expense: Mapped["SplitExpense"] = relationship("SplitExpense", back_populates="splits")
    member: Mapped["SplitMember"] = relationship("SplitMember", lazy="noload")


class SplitSettlement(Base):
    __tablename__ = "split_settlements"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_groups.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    from_member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_members.id", ondelete="CASCADE"), nullable=False
    )
    to_member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("split_members.id", ondelete="CASCADE"), nullable=False
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    settled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    from_member: Mapped["SplitMember"] = relationship(
        "SplitMember", foreign_keys=[from_member_id], lazy="noload"
    )
    to_member: Mapped["SplitMember"] = relationship(
        "SplitMember", foreign_keys=[to_member_id], lazy="noload"
    )


class SplitInvite(Base):
    __tablename__ = "split_invites"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    invite_code: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
