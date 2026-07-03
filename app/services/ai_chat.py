"""AI chat assistant with LLM intent classification and Groq API integration."""
import json
import logging
import re
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from calendar import month_abbr
from app.core.config import settings
from app.core.timeutil import now_app, month_bounds
from app.models.transaction import Transaction, CategoryEnum
from app.models.user import User
from app.schemas.ai import AiChatRequest, AiChatResponse

logger = logging.getLogger(__name__)

_groq_client = AsyncOpenAI(
    api_key=settings.groq_api_key,
    base_url="https://api.groq.com/openai/v1",
)

_VALID_INTENTS = {"topspend", "savings", "transfers", "compare", "text"}

_CLASSIFY_PROMPT = """You classify a personal-finance chat message into an intent and extract the month it refers to.

Intents:
- topspend: asking where/what they spend the most on, biggest category/merchant
- savings: asking how to save money or cut spending
- transfers: asking about UPI/person-to-person transfers
- compare: asking to compare spending between months/periods
- text: anything else (greetings, general questions)

Today's date: {today}

Return ONLY a JSON object, no explanations:
{{"intent": "topspend|savings|transfers|compare|text", "month": "YYYY-MM or null"}}

"month" is the calendar month the user asks about ("in April" -> that year's April,
"last month" -> the month before today). Use null when no month is mentioned."""


def _extract_json_object(raw: str) -> dict:
    """Parse a JSON object from an LLM reply, tolerating markdown fences."""
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    return json.loads(m.group(0) if m else raw)


async def _classify_intent(message: str) -> tuple[str, tuple[int, int] | None]:
    """Return (intent, (year, month) | None). Falls back to ("text", None) on any error."""
    today = now_app().date()
    try:
        response = await _groq_client.chat.completions.create(
            model=settings.groq_model,
            messages=[
                {"role": "system", "content": _CLASSIFY_PROMPT.format(today=today.isoformat())},
                {"role": "user", "content": message},
            ],
            temperature=0.0,
            max_tokens=60,
        )
        parsed = _extract_json_object(response.choices[0].message.content.strip())
        intent = parsed.get("intent")
        if intent not in _VALID_INTENTS:
            intent = "text"

        target = None
        month_str = parsed.get("month")
        if isinstance(month_str, str) and re.fullmatch(r"\d{4}-\d{2}", month_str):
            year, mon = int(month_str[:4]), int(month_str[5:7])
            if 1 <= mon <= 12:
                target = (year, mon)
        return intent, target
    except Exception as e:
        logger.warning("Intent classification failed: %s — falling back to 'text'", e)
        return "text", None


async def _get_summary(db: AsyncSession, user_id, year: int, month: int) -> dict:
    """Fetch month summary stats from DB."""
    start, end = month_bounds(year, month)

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
    start, end = month_bounds(year, month)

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


# Estimated achievable saving as a share of actual category spend
_SAVINGS_RATE = 0.15
_SAVINGS_TIP_TEXT = {
    "food": "Cook at home 2-3 days a week",
    "shopping": "Use cashback cards and wait for sales",
    "travel": "Try public transport or carpooling",
    "recharge": "Switch to annual plan for savings",
    "bills": "Review subscriptions, cancel unused ones",
    "transfer": "Track split expenses carefully",
    "others": "Review miscellaneous spending",
}


async def _build_savings_payload(db: AsyncSession, user_id, year: int, month: int) -> dict:
    """Savings tips with estimates derived from the user's actual category spend."""
    start, end = month_bounds(year, month)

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

    tips = []
    total_savings = 0
    for row in rows:
        spend = int(round(row.total or 0))
        if spend <= 0:
            continue
        cat = row.category.value
        save = max(50, round(spend * _SAVINGS_RATE))
        tips.append({"tip": _SAVINGS_TIP_TEXT.get(cat, "Review spending in this category"), "save": save})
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
    cur_start, cur_end = month_bounds(year, month)
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    prev_start, prev_end = month_bounds(prev_year, prev_month)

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


_MAX_HISTORY_MESSAGES = 10


async def handle_chat(request: AiChatRequest, db: AsyncSession, user: User) -> AiChatResponse:
    now = now_app()

    # 1. Classify intent + extract the month the user is asking about
    kind, target = await _classify_intent(request.message)
    year, month = target if target else (now.year, now.month)

    # 2. Build the structured payload from the DB first, so the reply can reference it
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
        kind, payload = "text", {}

    summary = await _get_summary(db, user.id, year, month)

    payload_section = ""
    if payload:
        payload_section = (
            "\nStructured data shown to the user alongside your reply "
            "(your reply MUST be consistent with it):\n"
            f"{json.dumps(payload, default=str)}\n"
        )

    system_prompt = f"""You are PayLens AI, a personal finance assistant for Indian users.
You have access to the user's Google Pay transaction data.

Summary for {month_abbr[month]} {year}:
- Total Spent: ₹{summary['total_spent']:,}
- Total Received: ₹{summary['total_received']:,}
- Transactions: {summary['count']}
- Top category: {summary['top_category']}
- Biggest merchant: {summary['top_merchant']}
{payload_section}
Answer in a friendly, concise manner.
Use ₹ symbol for amounts. Give actionable advice.
Never make up transaction data not present in the data above.
"""

    messages = [{"role": "system", "content": system_prompt}]
    for h in request.conversation_history[-_MAX_HISTORY_MESSAGES:]:
        messages.append({"role": h.role, "content": h.content})
    messages.append({"role": "user", "content": request.message})

    # 3. Generate the reply with the payload in context
    try:
        response = await _groq_client.chat.completions.create(
            model=settings.groq_model,
            messages=messages,
            temperature=0.7,
            max_tokens=512,
        )
        ai_text = response.choices[0].message.content.strip()
    except Exception as e:
        logger.error("Groq chat error: %s", e)
        ai_text = "Sorry, I'm having trouble connecting right now. Please try again."

    return AiChatResponse(kind=kind, text=ai_text, payload=payload)
