"""AI chat assistant with intent detection and Groq API integration."""
import logging
from openai import OpenAI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from datetime import datetime, date, timezone
from calendar import month_abbr
from app.core.config import settings
from app.models.transaction import Transaction, CategoryEnum
from app.models.user import User
from app.schemas.ai import AiChatRequest, AiChatResponse

logger = logging.getLogger(__name__)

_groq_client = OpenAI(
    api_key=settings.groq_api_key,
    base_url="https://api.groq.com/openai/v1",
)


def _detect_intent(message: str) -> str:
    msg = message.lower()
    if "most" in msg or "where" in msg:
        return "topspend"
    if "save" in msg or "2000" in msg:
        return "savings"
    if "upi" in msg or "transfer" in msg:
        return "transfers"
    if "compare" in msg or "last" in msg:
        return "compare"
    return "text"


async def _get_summary(db: AsyncSession, user_id, year: int, month: int) -> dict:
    """Fetch current month summary stats from DB."""
    from datetime import datetime
    start = datetime(year, month, 1)
    # last day of month
    if month == 12:
        end = datetime(year + 1, 1, 1)
    else:
        end = datetime(year, month + 1, 1)

    result = await db.execute(
        select(
            func.sum(Transaction.amount).filter(Transaction.is_sent == True).label("spent"),
            func.sum(Transaction.amount).filter(Transaction.is_sent == False).label("received"),
            func.count(Transaction.id).label("count"),
        ).where(
            and_(
                Transaction.user_id == user_id,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
    )
    row = result.one()
    spent = int(row.spent or 0)
    received = int(row.received or 0)
    count = row.count or 0

    # top category by spend
    cat_result = await db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.category)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(1)
    )
    top_cat_row = cat_result.first()
    top_category = top_cat_row.category.value if top_cat_row else "others"

    # top merchant by spend
    merch_result = await db.execute(
        select(Transaction.merchant_name, func.sum(Transaction.amount).label("total"))
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.merchant_name)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(1)
    )
    top_merch_row = merch_result.first()
    top_merchant = top_merch_row.merchant_name if top_merch_row else "N/A"

    return {
        "total_spent": spent,
        "total_received": received,
        "count": count,
        "top_category": top_category,
        "top_merchant": top_merchant,
    }


async def _build_topspend_payload(db: AsyncSession, user_id, year: int, month: int) -> dict:
    start = datetime(year, month, 1)
    end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)

    result = await db.execute(
        select(
            Transaction.category,
            func.sum(Transaction.amount).label("total"),
            func.count(Transaction.id).label("txn_count"),
        )
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.category)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(1)
    )
    row = result.first()
    if not row:
        return {"category": "others", "amount": 0, "percentage": 0, "txn_count": 0}

    # total spend for percentage calculation
    total_res = await db.execute(
        select(func.sum(Transaction.amount)).where(
            and_(
                Transaction.user_id == user_id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
    )
    total = int(total_res.scalar() or 1)
    cat_amount = int(row.total)
    return {
        "category": row.category.value,
        "amount": cat_amount,
        "percentage": round(cat_amount / total * 100),
        "txn_count": row.txn_count,
    }


async def _build_savings_payload(db: AsyncSession, user_id, year: int, month: int) -> dict:
    """Generate savings tips based on top spending categories."""
    start = datetime(year, month, 1)
    end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)

    result = await db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.is_sent == True,
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
        )
        .group_by(Transaction.category)
        .order_by(func.sum(Transaction.amount).desc())
        .limit(3)
    )
    rows = result.all()

    tip_map = {
        "food": ("Cook at home 2-3 days a week", 800),
        "shopping": ("Use cashback cards and wait for sales", 500),
        "travel": ("Try public transport or carpooling", 600),
        "recharge": ("Switch to annual plan for savings", 200),
        "bills": ("Review subscriptions, cancel unused ones", 300),
        "transfer": ("Track split expenses carefully", 200),
        "others": ("Review miscellaneous spending", 150),
    }

    tips = []
    total_savings = 0
    for row in rows:
        cat = row.category.value
        tip_text, save = tip_map.get(cat, ("Review spending in this category", 100))
        tips.append({"tip": tip_text, "save": save})
        total_savings += save

    return {"tips": tips, "total_savings": total_savings}


async def _build_transfers_payload(db: AsyncSession, user_id) -> dict:
    result = await db.execute(
        select(Transaction)
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.category == CategoryEnum.transfer,
            )
        )
        .order_by(Transaction.transaction_date.desc())
        .limit(3)
    )
    txns = result.scalars().all()
    from app.routers.transactions import _format_txn
    return {"transactions": [_format_txn(t) for t in txns]}


async def _build_compare_payload(db: AsyncSession, user_id, year: int, month: int) -> dict:
    def _month_range(y, m):
        start = datetime(y, m, 1)
        end = datetime(y + 1, 1, 1) if m == 12 else datetime(y, m + 1, 1)
        return start, end

    cur_start, cur_end = _month_range(year, month)
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    prev_start, prev_end = _month_range(prev_year, prev_month)

    async def _spend(start, end):
        res = await db.execute(
            select(func.sum(Transaction.amount)).where(
                and_(
                    Transaction.user_id == user_id,
                    Transaction.is_sent == True,
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date < end,
                )
            )
        )
        return int(res.scalar() or 0)

    cur_spend = await _spend(cur_start, cur_end)
    prev_spend = await _spend(prev_start, prev_end)

    # Per-category delta for breakdown string
    cat_res = await db.execute(
        select(
            Transaction.category,
            func.sum(Transaction.amount).filter(
                and_(Transaction.transaction_date >= cur_start, Transaction.transaction_date < cur_end)
            ).label("cur"),
            func.sum(Transaction.amount).filter(
                and_(Transaction.transaction_date >= prev_start, Transaction.transaction_date < prev_end)
            ).label("prev"),
        )
        .where(and_(Transaction.user_id == user_id, Transaction.is_sent == True))
        .group_by(Transaction.category)
    )
    deltas = []
    for row in cat_res.all():
        diff = int(row.cur or 0) - int(row.prev or 0)
        if diff != 0:
            deltas.append((row.category.value.capitalize(), diff))
    deltas.sort(key=lambda x: abs(x[1]), reverse=True)
    breakdown_parts = [f"{name} (+₹{d:,})" if d > 0 else f"{name} (-₹{abs(d):,})" for name, d in deltas[:2]]
    breakdown = "mostly " + " and ".join(breakdown_parts) if breakdown_parts else "similar spending pattern"

    return {
        "current_month": {"month": month_abbr[month], "amount": cur_spend},
        "previous_month": {"month": month_abbr[prev_month], "amount": prev_spend},
        "delta": cur_spend - prev_spend,
        "breakdown": breakdown,
    }


async def handle_chat(request: AiChatRequest, db: AsyncSession, user: User) -> AiChatResponse:
    now = datetime.now()
    year, month = now.year, now.month

    kind = _detect_intent(request.message)
    summary = await _get_summary(db, user.id, year, month)

    system_prompt = f"""You are PayLens AI, a personal finance assistant for Indian users.
You have access to the user's Google Pay transaction data.

User's current month summary:
- Total Spent: ₹{summary['total_spent']:,}
- Total Received: ₹{summary['total_received']:,}
- Transactions: {summary['count']}
- Top category: {summary['top_category']}
- Biggest merchant: {summary['top_merchant']}

Answer in a friendly, concise manner.
Use ₹ symbol for amounts. Give actionable advice.
Never make up transaction data not present in the summary above.
"""

    messages = [{"role": "system", "content": system_prompt}]
    for h in request.conversation_history:
        messages.append({"role": h.role, "content": h.content})
    messages.append({"role": "user", "content": request.message})

    try:
        response = _groq_client.chat.completions.create(
            model=settings.groq_model,
            messages=messages,
            temperature=0.7,
            max_tokens=512,
        )
        ai_text = response.choices[0].message.content.strip()
    except Exception as e:
        logger.error("Groq chat error: %s", e)
        ai_text = "Sorry, I'm having trouble connecting right now. Please try again."

    # Build payload per intent
    payload: dict = {}
    try:
        if kind == "topspend":
            payload = await _build_topspend_payload(db, user.id, year, month)
        elif kind == "savings":
            payload = await _build_savings_payload(db, user.id, year, month)
        elif kind == "transfers":
            payload = await _build_transfers_payload(db, user.id)
        elif kind == "compare":
            payload = await _build_compare_payload(db, user.id, year, month)
    except Exception as e:
        logger.error("Payload build error for kind=%s: %s", kind, e)

    return AiChatResponse(kind=kind, text=ai_text, payload=payload)
