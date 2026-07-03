"""
Splits router — Splitwise-style group expense sharing.

Balance convention (all amounts are integer rupees):
  positive  → that person owes the current user
  negative  → current user owes that person
"""

import uuid
import secrets
from datetime import datetime, date, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.splits import (
    SplitMember,
    SplitGroup,
    GroupMembership,
    SplitExpense,
    ExpenseSplit,
    SplitSettlement,
    SplitInvite,
)
from app.models.transaction import CategoryEnum
from app.models.user import User
from app.schemas.splits import (
    ExpenseCreate,
    GroupCreate,
    InviteCreate,
    MemberCreate,
    SettleCreate,
)

router = APIRouter(prefix="/splits", tags=["splits"])

INVITE_TTL_DAYS = 7


# ── Helpers ───────────────────────────────────────────────────────────────────


def _ok(data, message: str = "OK"):
    return {"success": True, "data": data, "message": message}


def _fmt_member(m: SplitMember) -> dict:
    return {
        "id": str(m.id),
        "name": m.name,
        "avatar_char": m.avatar_char,
        "color_hex": m.color_hex,
    }


def _relative_time(dt: datetime) -> str:
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = now - dt
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{delta.days}d ago"


async def _get_or_create_self(user: User, db: AsyncSession) -> SplitMember:
    result = await db.execute(
        select(SplitMember).where(
            SplitMember.user_id == user.id,
            SplitMember.is_self == True,  # noqa: E712
        )
    )
    member = result.scalars().first()
    if not member:
        member = SplitMember(
            user_id=user.id,
            name=user.name,
            avatar_char=user.name[0].upper(),
            color_hex="#6366F1",
            is_self=True,
        )
        db.add(member)
        await db.flush()
    return member


async def _compute_balance(
    self_id: uuid.UUID,
    friend_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession,
    group_id: uuid.UUID | None = None,
) -> int:
    """
    Returns net balance between self and one friend (integer rupees).
    Positive  → friend owes self.
    Negative  → self owes friend.
    """
    # What friend owes self: self paid, friend is in split
    q1 = (
        select(func.coalesce(func.sum(ExpenseSplit.share_amount), 0))
        .join(SplitExpense, ExpenseSplit.expense_id == SplitExpense.id)
        .where(
            SplitExpense.user_id == user_id,
            SplitExpense.paid_by_member_id == self_id,
            ExpenseSplit.member_id == friend_id,
        )
    )
    # What self owes friend: friend paid, self is in split
    q2 = (
        select(func.coalesce(func.sum(ExpenseSplit.share_amount), 0))
        .join(SplitExpense, ExpenseSplit.expense_id == SplitExpense.id)
        .where(
            SplitExpense.user_id == user_id,
            SplitExpense.paid_by_member_id == friend_id,
            ExpenseSplit.member_id == self_id,
        )
    )
    # Settlements: friend paid self (reduces friend's debt)
    q3 = select(func.coalesce(func.sum(SplitSettlement.amount), 0)).where(
        SplitSettlement.user_id == user_id,
        SplitSettlement.from_member_id == friend_id,
        SplitSettlement.to_member_id == self_id,
    )
    # Settlements: self paid friend (reduces self's debt)
    q4 = select(func.coalesce(func.sum(SplitSettlement.amount), 0)).where(
        SplitSettlement.user_id == user_id,
        SplitSettlement.from_member_id == self_id,
        SplitSettlement.to_member_id == friend_id,
    )

    if group_id is not None:
        q1 = q1.where(SplitExpense.group_id == group_id)
        q2 = q2.where(SplitExpense.group_id == group_id)
        q3 = q3.where(SplitSettlement.group_id == group_id)
        q4 = q4.where(SplitSettlement.group_id == group_id)

    r1 = await db.scalar(q1)
    r2 = await db.scalar(q2)
    r3 = await db.scalar(q3)
    r4 = await db.scalar(q4)

    return int(r1 or 0) - int(r2 or 0) - int(r3 or 0) + int(r4 or 0)


async def _all_friends(user_id: uuid.UUID, db: AsyncSession) -> list[SplitMember]:
    result = await db.execute(
        select(SplitMember).where(
            SplitMember.user_id == user_id,
            SplitMember.is_self == False,  # noqa: E712
        )
    )
    return list(result.scalars().all())


async def _group_members(group_id: uuid.UUID, db: AsyncSession) -> list[SplitMember]:
    result = await db.execute(
        select(SplitMember)
        .join(GroupMembership, GroupMembership.member_id == SplitMember.id)
        .where(GroupMembership.group_id == group_id)
    )
    return list(result.scalars().all())


def _split_shares(amount: int, n: int) -> list[int]:
    """Equal split of `amount` into `n` integer shares that sum exactly to `amount`.

    The first `amount % n` shares carry ₹1 extra.
    """
    base = amount // n
    remainder = amount % n
    return [base + 1 if i < remainder else base for i in range(n)]


def _simplify_hint(balances: dict[str, tuple[str, int]]) -> str | None:
    """
    balances: { member_id: (member_name, net_balance_with_self) }
    Returns a hint for the largest single outstanding debt in either direction.
    Positive balance = they owe self. Negative = self owes them.
    """
    outstanding = [(name, bal) for name, bal in balances.values() if bal != 0]
    if not outstanding:
        return None

    name, bal = max(outstanding, key=lambda x: abs(x[1]))
    if bal < 0:
        return f"Pay {name} ₹{-bal} to settle up"
    return f"Remind {name} to pay ₹{bal}"


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("/summary")
async def get_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Net balance card for the home screen."""
    self_member = await _get_or_create_self(current_user, db)
    friends = await _all_friends(current_user.id, db)

    total_owed_to_me = 0
    total_i_owe = 0

    for friend in friends:
        bal = await _compute_balance(self_member.id, friend.id, current_user.id, db)
        if bal > 0:
            total_owed_to_me += bal
        else:
            total_i_owe += -bal

    return _ok(
        {
            "net_balance": total_owed_to_me - total_i_owe,
            "total_owed_to_me": total_owed_to_me,
            "total_i_owe": total_i_owe,
        }
    )


@router.get("/groups")
async def list_groups(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """All groups with member list, total spend, and current user's balance."""
    self_member = await _get_or_create_self(current_user, db)

    result = await db.execute(
        select(SplitGroup)
        .where(SplitGroup.user_id == current_user.id)
        .order_by(SplitGroup.created_at.desc())
    )
    groups = list(result.scalars().all())

    out = []
    for g in groups:
        members = await _group_members(g.id, db)

        # Total spent in this group
        total_spent = await db.scalar(
            select(func.coalesce(func.sum(SplitExpense.amount), 0)).where(
                SplitExpense.group_id == g.id,
                SplitExpense.user_id == current_user.id,
            )
        )

        # Net balance for self within this group
        my_balance = 0
        for m in members:
            if m.id == self_member.id:
                continue
            bal = await _compute_balance(self_member.id, m.id, current_user.id, db, g.id)
            my_balance += bal

        out.append(
            {
                "id": str(g.id),
                "name": g.name,
                "emoji": g.emoji,
                "color_hex": g.color_hex,
                "members": [_fmt_member(m) for m in members],
                "my_balance": my_balance,
                "total_spent": int(total_spent or 0),
            }
        )

    return _ok(out)


@router.post("/groups", status_code=status.HTTP_201_CREATED)
async def create_group(
    payload: GroupCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new group. The current user (self) is always added."""
    self_member = await _get_or_create_self(current_user, db)

    group = SplitGroup(
        user_id=current_user.id,
        name=payload.name,
        emoji=payload.emoji,
        color_hex=payload.color_hex,
    )
    db.add(group)
    await db.flush()

    # Always add self
    member_ids_to_add: set[uuid.UUID] = {self_member.id}

    for mid in payload.member_ids:
        try:
            member_ids_to_add.add(uuid.UUID(mid))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid member_id: {mid}")

    # Validate all IDs belong to this user
    result = await db.execute(
        select(SplitMember).where(
            SplitMember.user_id == current_user.id,
            SplitMember.id.in_(member_ids_to_add),
        )
    )
    found = {m.id for m in result.scalars().all()}
    missing = member_ids_to_add - found
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown member IDs: {[str(x) for x in missing]}")

    for mid in member_ids_to_add:
        db.add(GroupMembership(group_id=group.id, member_id=mid))

    await db.flush()
    return _ok({"id": str(group.id), "name": group.name}, "Group created")


@router.get("/groups/{group_id}")
async def get_group(
    group_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Group detail with expenses list and debt-simplification hint."""
    try:
        gid = uuid.UUID(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group ID")

    result = await db.execute(
        select(SplitGroup).where(SplitGroup.id == gid, SplitGroup.user_id == current_user.id)
    )
    group = result.scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    self_member = await _get_or_create_self(current_user, db)
    members = await _group_members(gid, db)
    member_map = {m.id: m for m in members}

    # Total spent & balance
    total_spent = await db.scalar(
        select(func.coalesce(func.sum(SplitExpense.amount), 0)).where(
            SplitExpense.group_id == gid,
            SplitExpense.user_id == current_user.id,
        )
    )

    balances: dict[str, tuple[str, int]] = {}
    my_balance = 0
    for m in members:
        if m.id == self_member.id:
            continue
        bal = await _compute_balance(self_member.id, m.id, current_user.id, db, gid)
        balances[str(m.id)] = (m.name, bal)
        my_balance += bal

    simplify_hint = _simplify_hint(balances)

    # Expenses
    exp_result = await db.execute(
        select(SplitExpense)
        .where(SplitExpense.group_id == gid, SplitExpense.user_id == current_user.id)
        .order_by(SplitExpense.expense_date.desc(), SplitExpense.created_at.desc())
    )
    expenses_raw = list(exp_result.scalars().all())

    expenses_out = []
    for e in expenses_raw:
        # Load splits
        sp_result = await db.execute(
            select(ExpenseSplit).where(ExpenseSplit.expense_id == e.id)
        )
        splits = list(sp_result.scalars().all())

        # Load paid_by member
        pb_result = await db.execute(
            select(SplitMember).where(SplitMember.id == e.paid_by_member_id)
        )
        paid_by_member = pb_result.scalar_one_or_none()
        paid_by_name = paid_by_member.name if paid_by_member else "Unknown"

        split_names = []
        for sp in splits:
            m = member_map.get(sp.member_id)
            if m:
                split_names.append("you" if m.is_self else m.name)

        expenses_out.append(
            {
                "id": str(e.id),
                "description": e.description,
                "amount": e.amount,
                "paid_by_id": str(e.paid_by_member_id),
                "paid_by_name": paid_by_name,
                "date": e.expense_date.strftime("%-d %b"),
                "category": e.category.value,
                "split_among": split_names,
            }
        )

    return _ok(
        {
            "id": str(group.id),
            "name": group.name,
            "emoji": group.emoji,
            "color_hex": group.color_hex,
            "members": [_fmt_member(m) for m in members],
            "my_balance": my_balance,
            "total_spent": int(total_spent or 0),
            "simplify_hint": simplify_hint,
            "expenses": expenses_out,
        }
    )


@router.post("/expenses", status_code=status.HTTP_201_CREATED)
async def add_expense(
    payload: ExpenseCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add an expense to a group and record the per-member splits."""
    try:
        gid = uuid.UUID(payload.group_id)
        paid_by_id = uuid.UUID(payload.paid_by_id)
        # Dedupe while preserving order — duplicates would double-charge a member
        split_ids = list(dict.fromkeys(uuid.UUID(s) for s in payload.split_among))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid UUID: {exc}")

    # Validate category
    try:
        cat = CategoryEnum(payload.category.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid category: {payload.category}")

    # Verify group ownership
    g_result = await db.execute(
        select(SplitGroup).where(SplitGroup.id == gid, SplitGroup.user_id == current_user.id)
    )
    if not g_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Group not found")

    # Verify all members belong to the group
    group_member_ids_result = await db.execute(
        select(GroupMembership.member_id).where(GroupMembership.group_id == gid)
    )
    group_member_ids = {row for row in group_member_ids_result.scalars().all()}

    required = set(split_ids) | {paid_by_id}
    invalid = required - group_member_ids
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"Members not in group: {[str(x) for x in invalid]}",
        )

    # Create expense
    expense = SplitExpense(
        group_id=gid,
        user_id=current_user.id,
        description=payload.description,
        amount=payload.amount,
        paid_by_member_id=paid_by_id,
        category=cat,
        expense_date=payload.date,
    )
    db.add(expense)
    await db.flush()

    # Equal split; shares sum exactly to the amount (remainder spread over first members)
    shares = _split_shares(payload.amount, len(split_ids))
    for mid, share in zip(split_ids, shares):
        db.add(ExpenseSplit(expense_id=expense.id, member_id=mid, share_amount=share))

    await db.flush()
    return _ok({"id": str(expense.id)}, "Expense added")


@router.get("/friends")
async def list_friends(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """All friends with per-friend net balance."""
    self_member = await _get_or_create_self(current_user, db)
    friends = await _all_friends(current_user.id, db)

    out = []
    for f in friends:
        bal = await _compute_balance(self_member.id, f.id, current_user.id, db)
        out.append(
            {
                "id": str(f.id),
                "name": f.name,
                "avatar_char": f.avatar_char,
                "color_hex": f.color_hex,
                "phone": f.phone,
                "balance_with_me": bal,
            }
        )

    return _ok(out)


@router.post("/members", status_code=status.HTTP_201_CREATED)
async def add_member(
    payload: MemberCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Add a friend/member to the current user's contacts."""
    member = SplitMember(
        user_id=current_user.id,
        name=payload.name,
        avatar_char=payload.avatar_char,
        color_hex=payload.color_hex,
        phone=payload.phone,
        is_self=False,
    )
    db.add(member)
    await db.flush()
    return _ok(
        {
            "id": str(member.id),
            "name": member.name,
            "avatar_char": member.avatar_char,
            "color_hex": member.color_hex,
            "phone": member.phone,
        },
        "Member added",
    )


@router.post("/settle", status_code=status.HTTP_201_CREATED)
async def settle(
    payload: SettleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Record a settlement within a group.
    direction="paying": the current user pays `friend_id`.
    direction="receiving": `friend_id` pays the current user.
    """
    self_member = await _get_or_create_self(current_user, db)

    try:
        friend_uuid = uuid.UUID(payload.friend_id)
        group_uuid = uuid.UUID(payload.group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid friend_id or group_id")

    # Verify group ownership
    g_result = await db.execute(
        select(SplitGroup).where(
            SplitGroup.id == group_uuid, SplitGroup.user_id == current_user.id
        )
    )
    if not g_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Group not found")

    # Verify friend belongs to this user
    f_result = await db.execute(
        select(SplitMember).where(
            SplitMember.id == friend_uuid,
            SplitMember.user_id == current_user.id,
            SplitMember.is_self == False,  # noqa: E712
        )
    )
    if not f_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Friend not found")

    # Verify friend is a member of the group being settled
    m_result = await db.execute(
        select(GroupMembership).where(
            GroupMembership.group_id == group_uuid,
            GroupMembership.member_id == friend_uuid,
        )
    )
    if not m_result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Friend is not a member of this group")

    if payload.direction == "paying":
        from_id, to_id = self_member.id, friend_uuid
    else:
        from_id, to_id = friend_uuid, self_member.id

    settlement = SplitSettlement(
        group_id=group_uuid,
        user_id=current_user.id,
        from_member_id=from_id,
        to_member_id=to_id,
        amount=payload.amount,
    )
    db.add(settlement)
    await db.flush()
    return _ok({"id": str(settlement.id)}, "Settlement recorded")


@router.get("/activity")
async def get_activity(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Paginated activity feed combining expenses and settlements."""
    offset = (page - 1) * limit

    # Fetch expenses with group info
    exp_result = await db.execute(
        select(SplitExpense, SplitGroup, SplitMember)
        .join(SplitGroup, SplitExpense.group_id == SplitGroup.id)
        .join(SplitMember, SplitExpense.paid_by_member_id == SplitMember.id)
        .where(SplitExpense.user_id == current_user.id)
        .order_by(SplitExpense.created_at.desc())
    )
    expenses = exp_result.all()

    # Fetch settlements with group info
    sett_result = await db.execute(
        select(SplitSettlement, SplitMember)
        .join(SplitMember, SplitSettlement.from_member_id == SplitMember.id)
        .where(SplitSettlement.user_id == current_user.id)
        .order_by(SplitSettlement.settled_at.desc())
    )
    settlements = sett_result.all()

    # Build unified activity list
    items: list[dict] = []

    for expense, group, payer in expenses:
        items.append(
            {
                "_ts": expense.created_at,
                "actor_id": str(expense.paid_by_member_id),
                "actor_name": payer.name,
                "actor_avatar": payer.avatar_char,
                "actor_color": payer.color_hex,
                "action": "added",
                "amount": expense.amount,
                "group_id": str(expense.group_id),
                "group_name": group.name,
                "timestamp": _relative_time(expense.created_at),
                "is_settle": False,
            }
        )

    for sett, from_member in settlements:
        group_name = ""
        if sett.group_id:
            g_result = await db.execute(
                select(SplitGroup.name).where(SplitGroup.id == sett.group_id)
            )
            group_name = g_result.scalar_one_or_none() or ""

        items.append(
            {
                "_ts": sett.settled_at,
                "actor_id": str(sett.from_member_id),
                "actor_name": from_member.name,
                "actor_avatar": from_member.avatar_char,
                "actor_color": from_member.color_hex,
                "action": "settled",
                "amount": sett.amount,
                "group_id": str(sett.group_id) if sett.group_id else None,
                "group_name": group_name,
                "timestamp": _relative_time(sett.settled_at),
                "is_settle": True,
            }
        )

    # Sort by timestamp, paginate, strip internal key
    items.sort(key=lambda x: x["_ts"], reverse=True)
    page_items = items[offset : offset + limit]
    for item in page_items:
        del item["_ts"]

    return _ok({"items": page_items})


@router.post("/invite")
async def generate_invite(
    payload: InviteCreate,  # noqa: ARG001 — reserved for future fields
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate a one-time invite link valid for 7 days."""
    code = secrets.token_urlsafe(8)
    expires_at = datetime.now(timezone.utc) + timedelta(days=INVITE_TTL_DAYS)

    invite = SplitInvite(
        user_id=current_user.id,
        invite_code=code,
        expires_at=expires_at,
    )
    db.add(invite)
    await db.flush()

    return _ok(
        {
            "invite_url": f"paylens.app/invite/{code}",
            "expires_at": expires_at.isoformat(),
        }
    )
