import hashlib
import logging
import uuid
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Header, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.ratelimit import limiter
from app.models.user import User
from app.models.transaction import Transaction, CategoryEnum
from app.models.pdf_import import PdfImport, ImportStatus
from app.schemas.transaction import DriveImportRequest
from app.services.pdf_parser import parse_pdf
from app.services.categorizer import categorize_merchants
from app.services import drive as drive_svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/import", tags=["import"])

MAX_PDF_BYTES = 20 * 1024 * 1024  # 20 MB
_PDF_MAGIC = b"%PDF"


async def _read_upload_capped(file: UploadFile) -> bytes:
    """Read an upload in chunks, aborting as soon as it exceeds the size cap."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_PDF_BYTES:
            raise HTTPException(status_code=413, detail="File too large (max 20 MB)")
        chunks.append(chunk)
    return b"".join(chunks)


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


async def _check_already_imported(pdf_bytes: bytes, user: User, db: AsyncSession) -> str:
    """Return the sha256 of the PDF; raise 409 if this user already imported it."""
    content_hash = hashlib.sha256(pdf_bytes).hexdigest()
    existing = await db.execute(
        select(PdfImport).where(
            PdfImport.user_id == user.id,
            PdfImport.content_hash == content_hash,
            PdfImport.status == ImportStatus.done,
        )
    )
    prior = existing.scalars().first()
    if prior:
        raise HTTPException(
            status_code=409,
            detail=f"This statement was already imported on {prior.imported_at.date().isoformat()}",
        )
    return content_hash


async def _process_pdf(
    pdf_bytes: bytes,
    filename: str,
    content_hash: str,
    user: User,
    db: AsyncSession,
    access_token: str | None = None,
    upload_pdf_to_drive: bool = True,
) -> tuple[PdfImport, dict]:
    """Parse PDF, deduplicate, categorize, persist transactions.

    Returns (PdfImport record, stats dict with parsed/skipped counts).
    """
    pdf_import = PdfImport(
        user_id=user.id,
        filename=filename,
        content_hash=content_hash,
        status=ImportStatus.processing,
        total_transactions=0,
    )
    db.add(pdf_import)
    # Commit now so a FAILED status survives the rollback triggered by a raise below
    await db.commit()

    try:
        parse_result = await run_in_threadpool(parse_pdf, pdf_bytes)

        # Collect existing UPI refs to skip duplicates across imports
        existing_upis_result = await db.execute(
            select(Transaction.upi_ref).where(
                Transaction.user_id == user.id,
                Transaction.upi_ref.isnot(None),
            )
        )
        existing_upis: set[str] = {r[0] for r in existing_upis_result.all()}

        skipped_cross_import = 0
        new_txns = []
        for p in parse_result.transactions:
            if p.upi_ref and p.upi_ref in existing_upis:
                skipped_cross_import += 1
                continue
            new_txns.append(p)
            if p.upi_ref:
                existing_upis.add(p.upi_ref)

        # Single batch Groq categorization
        merchant_names = [t.merchant_name for t in new_txns]
        categories = await categorize_merchants(merchant_names)

        txn_records = []
        for p, cat_str in zip(new_txns, categories):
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
                    folder_id = await run_in_threadpool(
                        drive_svc.get_or_create_paylens_folder, access_token
                    )
                    user.drive_folder_id = folder_id

                # Skip the PDF upload when the file already lives in Drive
                # (Drive imports) — only the JSON snapshot is stored then
                if upload_pdf_to_drive:
                    drive_file_id = await run_in_threadpool(
                        drive_svc.upload_file_to_drive, access_token, folder_id, filename, pdf_bytes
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
                await run_in_threadpool(
                    drive_svc.upload_json_snapshot,
                    access_token, folder_id, filename.replace(".pdf", "_snapshot.json"), snapshot
                )
            except Exception:
                logger.warning("Drive upload failed for import %s", pdf_import.id, exc_info=True)

        await db.flush()

    except Exception:
        logger.exception("PDF processing failed for import %s", pdf_import.id)
        pdf_import.status = ImportStatus.failed
        await db.commit()  # persist FAILED before raising — the raise rolls back the session
        raise HTTPException(status_code=500, detail="PDF processing failed")

    stats = {
        "parsed_count": len(parse_result.transactions),
        "skipped_duplicates": skipped_cross_import + parse_result.deduped_in_file,
        "skipped_unparsed": parse_result.skipped_no_direction,
    }
    return pdf_import, stats


@router.post("/upload")
@limiter.limit("5/minute")
async def upload_pdf(
    request: Request,
    file: UploadFile = File(...),
    x_google_access_token: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")

    pdf_bytes = await _read_upload_capped(file)
    if not pdf_bytes.startswith(_PDF_MAGIC):
        raise HTTPException(status_code=400, detail="File is not a valid PDF")

    content_hash = await _check_already_imported(pdf_bytes, current_user, db)
    imp, stats = await _process_pdf(
        pdf_bytes, file.filename, content_hash, current_user, db,
        access_token=x_google_access_token, upload_pdf_to_drive=True,
    )
    return _ok(_fmt_import(imp) | stats, f"Imported {imp.total_transactions} transactions")


@router.post("/drive")
@limiter.limit("5/minute")
async def import_from_drive(
    request: Request,
    payload: DriveImportRequest,
    x_google_access_token: str | None = Header(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not x_google_access_token:
        raise HTTPException(status_code=400, detail="X-Google-Access-Token header required for Drive access")

    pdf_bytes = await run_in_threadpool(
        drive_svc.download_file_from_drive, x_google_access_token, payload.drive_file_id
    )
    if not pdf_bytes.startswith(_PDF_MAGIC):
        raise HTTPException(status_code=400, detail="Drive file is not a valid PDF")
    filename = f"drive_{payload.drive_file_id}.pdf"
    content_hash = await _check_already_imported(pdf_bytes, current_user, db)
    imp, stats = await _process_pdf(
        pdf_bytes, filename, content_hash, current_user, db,
        access_token=x_google_access_token, upload_pdf_to_drive=False,
    )
    imp.drive_file_id = payload.drive_file_id
    await db.flush()
    return _ok(_fmt_import(imp) | stats, f"Imported {imp.total_transactions} transactions from Drive")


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
    import_id: uuid.UUID,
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
