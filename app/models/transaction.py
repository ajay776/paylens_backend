import uuid
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import String, Boolean, DateTime, Numeric, ForeignKey, Text, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base
import enum


class CategoryEnum(str, enum.Enum):
    food = "food"
    shopping = "shopping"
    recharge = "recharge"
    travel = "travel"
    salary="salary"
    transfer = "transfer"
    grocery="grocery"
    medical="medical"
    fuel="fuel"
    bills = "bills"
    others = "others"


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    pdf_import_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pdf_imports.id", ondelete="CASCADE"), nullable=True)
    transaction_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    merchant_name: Mapped[str] = mapped_column(String, nullable=False)
    merchant_sub: Mapped[str] = mapped_column(String, nullable=False, default="")
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    is_sent: Mapped[bool] = mapped_column(Boolean, nullable=False)
    category: Mapped[CategoryEnum] = mapped_column(SAEnum(CategoryEnum, name="categoryenum", create_type=False), nullable=False, default=CategoryEnum.others)
    upi_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_categorized_by_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    user: Mapped["User"] = relationship("User", back_populates="transactions")  # noqa: F821
