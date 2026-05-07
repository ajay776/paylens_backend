from pydantic import BaseModel
from app.models.transaction import CategoryEnum


class TransactionOut(BaseModel):
    id: str
    merchant: str
    sub: str
    amount: int
    is_sent: bool
    category: str
    date_display: str
    upi_ref: str | None = None
    created_at: str

    model_config = {"from_attributes": True}


class CategoryUpdateRequest(BaseModel):
    category: CategoryEnum


class PdfImportOut(BaseModel):
    id: str
    filename: str
    drive_file_id: str | None = None
    status: str
    total_transactions: int
    imported_at: str

    model_config = {"from_attributes": True}


class DriveImportRequest(BaseModel):
    drive_file_id: str
