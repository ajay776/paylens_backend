from datetime import date
from typing import Literal, Optional
from pydantic import BaseModel, Field


# ── Members ──────────────────────────────────────────────────────────────────

class MemberCreate(BaseModel):
    name: str
    avatar_char: str = Field(..., min_length=1, max_length=2)
    color_hex: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")
    phone: Optional[str] = None


# ── Groups ────────────────────────────────────────────────────────────────────

class GroupCreate(BaseModel):
    name: str
    emoji: str = "👥"
    color_hex: str = Field(default="#6366F1", pattern=r"^#[0-9A-Fa-f]{6}$")
    member_ids: list[str] = Field(default_factory=list)


# ── Expenses ──────────────────────────────────────────────────────────────────

class ExpenseCreate(BaseModel):
    description: str
    amount: int = Field(..., gt=0)
    paid_by_id: str
    group_id: str
    split_among: list[str] = Field(..., min_length=1)
    category: str = "food"
    date: date


# ── Settle ────────────────────────────────────────────────────────────────────

class SettleCreate(BaseModel):
    friend_id: str  # SplitMember UUID — the friend being settled with
    amount: int = Field(..., gt=0)
    group_id: str  # settlements are always scoped to a group so balances reconcile
    direction: Literal["paying", "receiving"] = "paying"  # paying = I pay friend; receiving = friend pays me


# ── Invite ────────────────────────────────────────────────────────────────────

class InviteCreate(BaseModel):
    pass  # body unused for now; code is generated server-side
