import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, DateTime, ForeignKey, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID
from app.core.database import Base
import enum


class ImportStatus(str, enum.Enum):
    processing = "PROCESSING"
    done = "DONE"
    failed = "FAILED"


class PdfImport(Base):
    __tablename__ = "pdf_imports"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    drive_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)  # sha256 of the PDF bytes
    status: Mapped[ImportStatus] = mapped_column(SAEnum(ImportStatus, name="importstatus", create_type=False, values_callable=lambda obj: [e.value for e in obj]), nullable=False, default=ImportStatus.processing)
    total_transactions: Mapped[int] = mapped_column(Integer, default=0)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    user: Mapped["User"] = relationship("User", back_populates="pdf_imports")  # noqa: F821
