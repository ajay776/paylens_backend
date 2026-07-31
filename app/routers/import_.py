from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.models.transaction import Transaction, CategoryEnum
from app.models.pdf_import import PdfImport, ImportStatus
from app.schemas.transaction import DriveImportRequest
from app.services.pdf_parser import parse_pdf
from app.services.categorizer import categorize_merchants
from app.services import drive as drive_svc

router = APIRouter(prefix="/import", tags=["import"])


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


def _fmt_import(imp: PdfImport) -> dict:
    return {
        "id": str(imp.id),
        "filename": imp.filename,
        "drive_file_id": imp.drive_file_id,
        "status": imp.status.value,
        "total_transactions": imp.total_transactions,
        "imported_at": imp.imported_at.isoformat(),
    }


async def _process_pdf(
    pdf_bytes: bytes,
    filename: str,
    user: User,
    db: AsyncSession,
    access_token: str | None = None,
) -> PdfImport:
    """Parse PDF, deduplicate, categorize, persist transactions and return PdfImport record."""
    pdf_import = PdfImport(
        user_id=user.id,
        filename=filename,
        status=ImportStatus.processing,
        total_transactions=0,
    )
    db.add(pdf_import)
    await db.flush()

    try:
        parsed = parse_pdf(pdf_bytes)

        # Collect existing UPI refs to skip duplicates across imports
        existing_upis_result = await db.execute(
            select(Transaction.upi_ref).where(
                Transaction.user_id == user.id,
                Transaction.upi_ref.isnot(None),
            )
        )
        existing_upis: set[str] = {r[0] for r in existing_upis_result.all()}

        new_txns = []
        for p in parsed:
            if p.upi_ref and p.upi_ref in existing_upis:
                continue
            new_txns.append(p)
            if p.upi_ref:
                existing_upis.add(p.upi_ref)

        # Single batch Groq categorization
        merchant_names = [t.merchant_name for t in new_txns]
        BATCH_SIZE=10
        all_categories=[]
        for i in range(0,len(merchant_names),BATCH_SIZE):

            batch=merchant_names[i:i+BATCH_SIZE]

            unique_merchant=list(dict.fromkeys(batch))

            categories=categorize_merchants(unique_merchant)

            mapping=dict(zip(unique_merchant,categories))

            batch_category=[mapping[name] for name in batch]

            all_categories.extend(batch_category)

        txn_records = []
        for p, cat_str in zip(new_txns, all_categories):
            cat = CategoryEnum(cat_str) if cat_str in {c.value for c in CategoryEnum} else CategoryEnum.others
            txn_records.append(
                Transaction(
                    user_id=user.id,
                    pdf_import_id=pdf_import.id,
                    transaction_date=p.transaction_date,
                    merchant_name=p.merchant_name,
                    merchant_sub=p.merchant_sub,
                    amount=p.amount,
                    is_sent=p.is_sent,
                    category=cat,
                    upi_ref=p.upi_ref,
                    raw_text=p.raw_text,
                    is_categorized_by_ai=True,
                )
            )

        db.add_all(txn_records)

        pdf_import.status = ImportStatus.done
        pdf_import.total_transactions = len(txn_records)

        # Upload PDF + JSON snapshot to Drive if we have an access token
        if access_token:
            try:
                folder_id = user.drive_folder_id
                if not folder_id:
                    folder_id = drive_svc.get_or_create_paylens_folder(access_token)
                    user.drive_folder_id = folder_id

                drive_file_id = drive_svc.upload_file_to_drive(
                    access_token, folder_id, filename, pdf_bytes
                )
                pdf_import.drive_file_id = drive_file_id

                snapshot = {
                    "filename": filename,
                    "transactions": [
                        {
                            "date": str(t.transaction_date),
                            "merchant": t.merchant_name,
                            "amount": str(t.amount),
                            "is_sent": t.is_sent,
                            "category": t.category.value,
                            "upi_ref": t.upi_ref,
                        }
                        for t in txn_records
                    ],
                }
                drive_svc.upload_json_snapshot(
                    access_token, folder_id, filename.replace(".pdf", "_snapshot.json"), snapshot
                )
            except Exception:
                pass  # Drive upload is best-effort; don't fail the import

        await db.flush()

    except Exception as e:
        pdf_import.status = ImportStatus.failed
        await db.flush()
        raise HTTPException(status_code=500, detail=f"PDF processing failed: {e}")

    return pdf_import


@router.post("/upload")
async def upload_pdf(
    file: UploadFile = File(...),
    x_google_access_token: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")

    pdf_bytes = await file.read()
    if len(pdf_bytes) > 20 * 1024 * 1024:  # 20 MB guard
        raise HTTPException(status_code=413, detail="File too large (max 20 MB)")

    imp = await _process_pdf(pdf_bytes, file.filename, current_user, db, x_google_access_token)
    return _ok(_fmt_import(imp), f"Imported {imp.total_transactions} transactions")


@router.post("/drive")
async def import_from_drive(
    payload: DriveImportRequest,
    x_google_access_token: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not x_google_access_token:
        raise HTTPException(status_code=400, detail="X-Google-Access-Token header required for Drive access")

    pdf_bytes = drive_svc.download_file_from_drive(x_google_access_token, payload.drive_file_id)
    filename = f"drive_{payload.drive_file_id}.pdf"
    imp = await _process_pdf(pdf_bytes, filename, current_user, db, x_google_access_token)
    imp.drive_file_id = payload.drive_file_id
    await db.flush()
    return _ok(_fmt_import(imp), f"Imported {imp.total_transactions} transactions from Drive")


@router.get("/history")
async def import_history(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(PdfImport)
        .where(PdfImport.user_id == current_user.id)
        .order_by(PdfImport.imported_at.desc())
    )
    imports = result.scalars().all()
    return _ok([_fmt_import(i) for i in imports])


@router.delete("/{import_id}")
async def delete_import(
    import_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(PdfImport).where(
            PdfImport.id == import_id,
            PdfImport.user_id == current_user.id,
        )
    )
    imp = result.scalar_one_or_none()
    if not imp:
        raise HTTPException(status_code=404, detail="Import not found")

    await db.delete(imp)
    return _ok(None, "Import and associated transactions deleted")
