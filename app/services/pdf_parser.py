"""Parse Google Pay India PDF statements using pypdfium2."""
import re
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass, field
from app.core.timeutil import APP_TZ


@dataclass
class ParsedTransaction:
    transaction_date: datetime
    merchant_name: str
    merchant_sub: str
    amount: Decimal
    is_sent: bool
    upi_ref: str | None
    raw_text: str


@dataclass
class ParseResult:
    transactions: list[ParsedTransaction] = field(default_factory=list)
    skipped_no_direction: int = 0  # blocks with date+amount but no Paid to/Sent to/Received from
    deduped_in_file: int = 0  # blocks dropped as duplicate UPI refs within this PDF


# ── Regex patterns ────────────────────────────────────────────────────────────

# Date: "04 May 2025" or "04 May, 2025" or "04/05/2025"
_DATE_DMY = re.compile(
    r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec),?\s+(\d{4})\b",
    re.IGNORECASE,
)
_DATE_SLASH = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")

# Time: "1:42 PM" or "13:42"
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*(AM|PM)?\b", re.IGNORECASE)

# Amount: ₹1,234.56  or Rs. 1,234.56  or Rs 1234
_AMOUNT_RE = re.compile(r"(?:₹|Rs\.?\s*)([0-9,]+(?:\.[0-9]{1,2})?)")

# UPI reference number — prefer an explicitly labelled 12-digit ID; fall back to a
# bare 12-digit number only when the block mentions UPI (bare \d{12} also matches
# account numbers and order IDs, which caused false-duplicate drops)
_UPI_LABELED_RE = re.compile(
    r"UPI\s*(?:transaction\s+)?(?:ID|ref\w*)\s*[:#]?\s*(\d{12})", re.IGNORECASE
)
_UPI_BARE_RE = re.compile(r"\b(\d{12})\b")
_UPI_HINT_RE = re.compile(r"\bUPI\b", re.IGNORECASE)

# Direction keywords — a block MUST match one of these to count as a transaction
# (bare "To" matched the "to" in statement-period date ranges and created phantom rows)
_SENT_RE = re.compile(r"\b(Paid to|Sent to)\b", re.IGNORECASE)
_RECV_RE = re.compile(r"\bReceived from\b", re.IGNORECASE)

_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_date(text: str) -> datetime | None:
    m = _DATE_DMY.search(text)
    if m:
        day, mon_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        month = _MONTH_MAP.get(mon_str, 1)
        # Try to extract time from same line
        hour, minute = 0, 0
        tm = _TIME_RE.search(text)
        if tm:
            hour = int(tm.group(1))
            minute = int(tm.group(2))
            if tm.group(3) and tm.group(3).upper() == "PM" and hour != 12:
                hour += 12
            elif tm.group(3) and tm.group(3).upper() == "AM" and hour == 12:
                hour = 0
        try:
            return datetime(year, month, day, hour, minute, tzinfo=APP_TZ)
        except ValueError:
            return None

    m = _DATE_SLASH.search(text)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(year, month, day, tzinfo=APP_TZ)
        except ValueError:
            return None
    return None


def _parse_amount(text: str) -> Decimal | None:
    m = _AMOUNT_RE.search(text)
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _extract_merchant(text: str) -> tuple[str, str]:
    """Return (merchant_name, merchant_sub) from a transaction block."""
    # Strip direction keywords
    cleaned = re.sub(r"\b(Paid to|Sent to|Received from|To|From)\b", "", text, flags=re.IGNORECASE)
    # Strip bank/metadata noise before extracting merchant
    cleaned = re.sub(r"\bTransaction\s+ID\b.*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bPaid\s+by\b.*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bSelf\s+transfer\b.*", "", cleaned, flags=re.IGNORECASE)
    # Strip date, amount, UPI ref, time
    cleaned = _DATE_DMY.sub("", cleaned)
    cleaned = _DATE_SLASH.sub("", cleaned)
    cleaned = _AMOUNT_RE.sub("", cleaned)
    cleaned = _UPI_BARE_RE.sub("", cleaned)
    cleaned = _TIME_RE.sub("", cleaned)
    # Remove common noise tokens
    cleaned = re.sub(r"\b(UPI|IMPS|NEFT|Debit|Credit|A/c|AC)\b", "", cleaned, flags=re.IGNORECASE)
    parts = [p.strip() for p in re.split(r"[|\n\-–]", cleaned) if p.strip()]
    merchant_name = parts[0] if parts else "Unknown"
    merchant_sub = parts[1] if len(parts) > 1 else ""
    # Trim overly long strings
    merchant_name = merchant_name[:100].strip(" -:")
    merchant_sub = merchant_sub[:150].strip(" -:")
    return merchant_name, merchant_sub


def _extract_upi_ref(text: str) -> str | None:
    m = _UPI_LABELED_RE.search(text)
    if m:
        return m.group(1)
    if _UPI_HINT_RE.search(text):
        m = _UPI_BARE_RE.search(text)
        if m:
            return m.group(1)
    return None


def parse_pdf(pdf_bytes: bytes) -> ParseResult:
    """Extract transactions from a Google Pay PDF statement."""
    import pypdfium2 as pdfium

    full_text = ""
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        for page in pdf:
            textpage = page.get_textpage()
            full_text += textpage.get_text_range() + "\n"
            textpage.close()
    finally:
        pdf.close()

    return parse_statement_text(full_text)


def parse_statement_text(full_text: str) -> ParseResult:
    """Parse extracted statement text into transactions (separated for testability)."""
    result = ParseResult()

    # Split into logical blocks — each transaction starts with a date line.
    lines = full_text.splitlines()
    blocks: list[list[str]] = []
    current: list[str] = []

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if _DATE_DMY.search(line) or _DATE_SLASH.search(line):
            if current:
                blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)

    seen_upis: set[str] = set()

    for block in blocks:
        combined = " ".join(block)
        dt = _parse_date(combined)
        if not dt:
            continue
        amount = _parse_amount(combined)
        if not amount:
            continue

        # Require an explicit direction keyword — blocks without one are
        # statement headers/summaries, not transactions.
        # "Received from" wins: received blocks also carry a "Paid to <bank>"
        # metadata line naming the credited account.
        if _RECV_RE.search(combined):
            is_sent = False
        elif _SENT_RE.search(combined):
            is_sent = True
        else:
            result.skipped_no_direction += 1
            continue

        upi_ref = _extract_upi_ref(combined)

        # Deduplicate within this PDF by UPI ref
        if upi_ref and upi_ref in seen_upis:
            result.deduped_in_file += 1
            continue
        if upi_ref:
            seen_upis.add(upi_ref)

        merchant_name, merchant_sub = _extract_merchant(combined)

        result.transactions.append(
            ParsedTransaction(
                transaction_date=dt,
                merchant_name=merchant_name,
                merchant_sub=merchant_sub,
                amount=abs(amount),
                is_sent=is_sent,
                upi_ref=upi_ref,
                raw_text=combined[:500],
            )
        )

    return result
