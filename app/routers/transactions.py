import uuid
from datetime import date, timedelta, datetime
from fastapi import APIRouter, Depends, Query, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.timeutil import APP_TZ, today_app, month_bounds
from app.models.user import User
from app.models.transaction import Transaction, CategoryEnum
from app.schemas.transaction import CategoryUpdateRequest

router = APIRouter(prefix="/transactions", tags=["transactions"])


def _format_date_display(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(APP_TZ)
    today = today_app()
    if dt.date() == today:
        return f"Today, {dt.strftime('%I:%M %p')}"
    elif dt.date() == today - timedelta(days=1):
        return f"Yesterday, {dt.strftime('%I:%M %p')}"
    else:
        return dt.strftime("%-d %b, %I:%M %p")


def _format_txn(t: Transaction) -> dict:
    return {
        "id": str(t.id),
        "merchant": t.merchant_name,
        "sub": t.merchant_sub,
        "amount": int(round(t.amount)),
        "is_sent": t.is_sent,
        "category": t.category.value,
        "date_display": _format_date_display(t.transaction_date),
        "upi_ref": t.upi_ref,
        "created_at": t.created_at.isoformat(),
    }


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


@router.get("")
async def list_transactions(
    type: str | None = Query(None, description="sent | recv"),
    category: str | None = Query(None),
    month: str | None = Query(None, description="YYYY-MM"),
    search: str | None = Query(None),
    group_by: str | None = Query(None, description="name — group transactions by merchant name"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if group_by is not None and group_by != "name":
        raise HTTPException(status_code=400, detail="Invalid group_by value. Supported: 'name'")

    filters = [Transaction.user_id == current_user.id]

    if type == "sent":
        filters.append(Transaction.is_sent == True)
    elif type == "recv":
        filters.append(Transaction.is_sent == False)

    if category:
        try:
            cat_enum = CategoryEnum(category.lower())
            filters.append(Transaction.category == cat_enum)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid category: {category}")

    if month:
        try:
            year, mon = int(month[:4]), int(month[5:7])
            start, end = month_bounds(year, mon)
            filters.append(Transaction.transaction_date >= start)
            filters.append(Transaction.transaction_date < end)
        except (ValueError, IndexError):
            raise HTTPException(status_code=400, detail="Invalid month format. Use YYYY-MM")

    if search:
        # Escape LIKE wildcards so user input can't inject % / _ patterns
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters.append(Transaction.merchant_name.ilike(f"%{escaped}%", escape="\\"))

    if group_by == "name":
        offset = (page - 1) * limit
        group_result = await db.execute(
            select(
                Transaction.merchant_name,
                func.count(Transaction.id).label("transaction_count"),
                func.sum(Transaction.amount).label("total_amount"),
            )
            .where(and_(*filters))
            .group_by(Transaction.merchant_name)
            .order_by(func.sum(Transaction.amount).desc())
            .offset(offset)
            .limit(limit)
        )
        rows = group_result.all()
        data = [
            {
                "merchant": row.merchant_name,
                "transaction_count": row.transaction_count,
                "total_amount": int(round(row.total_amount)),
            }
            for row in rows
        ]
        return _ok(data)

    offset = (page - 1) * limit
    result = await db.execute(
        select(Transaction)
        .where(and_(*filters))
        .order_by(Transaction.transaction_date.desc())
        .offset(offset)
        .limit(limit)
    )
    txns = result.scalars().all()
    return _ok([_format_txn(t) for t in txns])


@router.patch("/{transaction_id}/category")
async def update_category(
    transaction_id: uuid.UUID,
    payload: CategoryUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.user_id == current_user.id,
        )
    )
    txn = result.scalar_one_or_none()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")

    txn.category = payload.category
    txn.is_categorized_by_ai = False
    await db.flush()
    return _ok(_format_txn(txn), "Category updated")
