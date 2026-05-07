from datetime import datetime, date, timedelta
from calendar import month_abbr
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.models.transaction import Transaction, CategoryEnum

router = APIRouter(prefix="/analytics", tags=["analytics"])

MERCHANT_COLORS = {
    "swiggy": "#FC8019",
    "zomato": "#E23744",
    "blinkit": "#F8CB46",
    "myntra": "#FF3F6C",
    "uber": "#1A1A1A",
    "amazon": "#FF9900",
    "flipkart": "#2874F0",
    "airtel": "#E40000",
    "ola": "#FDD836",
}
DEFAULT_COLOR = "#7C3AED"


def _ok(data, message="OK"):
    return {"success": True, "data": data, "message": message}


def _parse_month(month_str: str | None) -> tuple[int, int]:
    if month_str:
        try:
            year, mon = int(month_str[:4]), int(month_str[5:7])
            return year, mon
        except (ValueError, IndexError):
            raise HTTPException(status_code=400, detail="Invalid month format. Use YYYY-MM")
    now = datetime.now()
    return now.year, now.month


def _month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1)
    end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    return start, end


@router.get("/summary")
async def summary(
    month: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    year, mon = _parse_month(month)
    start, end = _month_bounds(year, mon)

    base = and_(
        Transaction.user_id == current_user.id,
        Transaction.transaction_date >= start,
        Transaction.transaction_date < end,
    )

    agg = await db.execute(
        select(
            func.sum(Transaction.amount).filter(Transaction.is_sent == True).label("spent"),
            func.sum(Transaction.amount).filter(Transaction.is_sent == False).label("received"),
            func.count(Transaction.id).label("count"),
        ).where(base)
    )
    row = agg.one()
    total_spent = int(row.spent or 0)
    total_received = int(row.received or 0)
    count = row.count or 0

    # Days elapsed in the month (for avg per day)
    today = date.today()
    if year == today.year and mon == today.month:
        days_elapsed = today.day
    else:
        import calendar
        days_elapsed = calendar.monthrange(year, mon)[1]
    avg_per_day = total_spent // max(days_elapsed, 1)

    top_cat_res = await db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(and_(base, Transaction.is_sent == True))
        .group_by(Transaction.category)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(1)
    )
    top_cat_row = top_cat_res.first()
    top_category = top_cat_row.category.value if top_cat_row else "others"

    top_merch_res = await db.execute(
        select(Transaction.merchant_name, func.sum(Transaction.amount).label("total"))
        .where(and_(base, Transaction.is_sent == True))
        .group_by(Transaction.merchant_name)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(1)
    )
    top_merch_row = top_merch_res.first()
    top_merchant = top_merch_row.merchant_name if top_merch_row else "N/A"

    return _ok({
        "total_spent": total_spent,
        "total_received": total_received,
        "transaction_count": count,
        "avg_per_day": avg_per_day,
        "top_category": top_category,
        "top_merchant": top_merchant,
    })


@router.get("/by-category")
async def by_category(
    month: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    year, mon = _parse_month(month)
    start, end = _month_bounds(year, mon)

    result = await db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(
            and_(
                Transaction.user_id == current_user.id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.category)
        .order_by(func.sum(Transaction.amount).desc())
    )
    rows = result.all()
    data = [
        {"category": r.category.value, "amount": int(r.total)}
        for r in rows
        if int(r.total) > 0
    ]
    return _ok(data)


@router.get("/monthly-trend")
async def monthly_trend(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return last 6 months of spend — always exactly 6 entries, oldest first."""
    today = date.today()
    months = []
    for i in range(5, -1, -1):
        # Go back i months from current
        year = today.year
        mon = today.month - i
        while mon <= 0:
            mon += 12
            year -= 1
        months.append((year, mon))

    spend_map: dict[tuple[int, int], int] = {}
    for year, mon in months:
        start, end = _month_bounds(year, mon)
        res = await db.execute(
            select(func.sum(Transaction.amount)).where(
                and_(
                    Transaction.user_id == current_user.id,
                    Transaction.is_sent == True,
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date < end,
                )
            )
        )
        spend_map[(year, mon)] = int(res.scalar() or 0)

    data = [
        {"month": month_abbr[mon], "value": spend_map.get((year, mon), 0)}
        for year, mon in months
    ]
    return _ok(data)


@router.get("/top-merchants")
async def top_merchants(
    month: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    year, mon = _parse_month(month)
    start, end = _month_bounds(year, mon)

    result = await db.execute(
        select(
            Transaction.merchant_name,
            func.sum(Transaction.amount).label("total"),
            func.count(Transaction.id).label("txns"),
        )
        .where(
            and_(
                Transaction.user_id == current_user.id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.merchant_name)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(5)
    )
    rows = result.all()

    data = []
    for r in rows:
        name = r.merchant_name
        color = MERCHANT_COLORS.get(name.lower(), DEFAULT_COLOR)
        data.append({
            "name": name,
            "logo": name[0].upper() if name else "?",
            "color": color,
            "amount": int(r.total),
            "txns": r.txns,
        })
    return _ok(data)


@router.get("/spending-heatmap")
async def spending_heatmap(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return 84 intensity values for the last 12 weeks (week 0 = oldest)."""
    today = date.today()
    # Align to the start of the current week (Monday)
    week_start = today - timedelta(days=today.weekday())
    # Go back 11 more weeks = 12 weeks total
    period_start = week_start - timedelta(weeks=11)

    result = await db.execute(
        select(
            func.date(Transaction.transaction_date).label("day"),
            func.sum(Transaction.amount).label("total"),
        )
        .where(
            and_(
                Transaction.user_id == current_user.id,
                Transaction.is_sent == True,
                func.date(Transaction.transaction_date) >= period_start,
                func.date(Transaction.transaction_date) <= today,
            )
        )
        .group_by(func.date(Transaction.transaction_date))
    )
    spend_by_day: dict[date, int] = {}
    for row in result.all():
        day = row.day if isinstance(row.day, date) else datetime.strptime(str(row.day), "%Y-%m-%d").date()
        spend_by_day[day] = int(row.total)

    def _intensity(amount: int) -> int:
        if amount == 0:
            return 0
        if amount <= 200:
            return 1
        if amount <= 500:
            return 2
        if amount <= 1500:
            return 3
        return 4

    heatmap: list[int] = []
    for week in range(12):
        for day_offset in range(7):
            d = period_start + timedelta(weeks=week, days=day_offset)
            heatmap.append(_intensity(spend_by_day.get(d, 0)))

    return _ok({"heatmap": heatmap})
