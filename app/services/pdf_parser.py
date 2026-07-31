"""Parse Google Pay India PDF statements using pypdfium2."""
import re
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass, field
import traceback


@dataclass
class ParsedTransaction:
    transaction_date: datetime
    merchant_name: str
    merchant_sub: str
    amount: Decimal
    is_sent: bool
    upi_ref: str | None
    raw_text: str


# ── Regex patterns ────────────────────────────────────────────────────────────

# Date: "04 May 2025" or "04 May, 2025" or "04/05/2025 or Jul 28,2026"
_DATE_DMY = re.compile(
    r"\b(?:"
    r"(\d{1,2})\s+"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r",?\s+"
    r"(\d{4})"
    r"|"
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"\s+"
    r"(\d{1,2})"
    r",?\s*"
    r"(\d{4})"
    r")\b",

    re.IGNORECASE,
)
_DATE_SLASH = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")

# Time: "1:42 PM" or "13:42"
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*(AM|PM)?\b", re.IGNORECASE)

# Amount: ₹1,234.56  or Rs. 1,234.56  or Rs 1234
_AMOUNT_RE=re.compile(r"(?:₹|Rs\.?)\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)")

# UPI reference number (12-digit numeric typical)
_UPI_RE = re.compile(r"\b(\d{12})\b")

# Direction keywords
_SENT_RE = re.compile(r"\b(?:Paid(?:\s+to)?|Sent(?:\s+to)?)\b",re.IGNORECASE)
_RECV_RE = re.compile(r"\bReceived(?:\s+from)?\b", re.IGNORECASE)

# Transaction ID Number (Alpha Numeric)
_TRANSACTION_ID_RE=re.compile(r"Transaction\s+ID\s*[:\-]?\s*([A-Za-z0-9]+)")

# Account Number 
_ACCOUNT_NUMBER_RE=re.compile(r"\b\d{4}[Xx*]+\d{4}\b")

_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_date(text: str) -> datetime | None:
    m = _DATE_DMY.search(text)
    if m:
        if m.group(1):
            day, mon_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3)) #DD MM YYYY
        else:
            mon_str,day,year =   m.group(4).lower(),int(m.group(5)),int(m.group(6))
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
            return datetime(year, month, day, hour, minute)
        except ValueError:
            return None

    m = _DATE_SLASH.search(text)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(year, month, day)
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

def _extra_merchant(text:str)->tuple[str]:
    cleaned=re.sub(r"\b(paid by|paid to|paid|received|received from|Credited to|from)\b","",text,flags=re.IGNORECASE)

    cleaned=_DATE_DMY.sub("",cleaned)

    cleaned=_TIME_RE.sub("",cleaned)

    cleaned=_AMOUNT_RE.sub("",cleaned)

    cleaned=_UPI_RE.sub("",cleaned)

    cleaned=_TRANSACTION_ID_RE.sub("",cleaned)

    cleaned=_ACCOUNT_NUMBER_RE.sub("",cleaned)

    cleaned=re.sub(r"\b(credit|debit)\b","",cleaned,flags=re.IGNORECASE)

    cleaned=re.sub(r"\b(?:Transaction(?:\s+Details|\s+ID)?|Date|Time|Type|Merchant|UPI\s+Ref|Amount|Status)\b","",cleaned,flags=re.IGNORECASE)
    cleaned=re.sub(r"UTR\s+No\.?\s*\s*","",cleaned,flags=re.IGNORECASE)
    cleaned=re.sub(r"\(₹\)", "", cleaned)


    parts=[p.strip() for p in re.split(r"[|\n\-–]",cleaned) if p.strip()]

    merchant_name=parts[0] if parts else "Unknown"


    merchant_sub=parts[1] if len(parts) > 1 else ""

    merchant_name = merchant_name[:100].strip(" -:") 

    merchant_sub = merchant_sub[:150].strip(" -:") 
    
    return merchant_name , merchant_sub


def parse_pdf(pdf_bytes: bytes) -> list[ParsedTransaction]:
    """Extract transactions from a Google Pay PDF statement."""
    import pypdfium2 as pdfium

    transactions: list[ParsedTransaction] = []
    full_text = ""

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        for page in pdf:
            textpage = page.get_textpage()
            text = textpage.get_text_range()
            text=re.sub(r"Page\s+\d+\s+of\s+\d+.*","",text,flags=re.IGNORECASE|re.DOTALL)
            full_text += text + "\n"
            textpage.close()
    finally:
        pdf.close()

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
      
        is_sent = True  # default: outflow
        if _SENT_RE.search(combined):
            is_sent = True
        elif _RECV_RE.search(combined):
            is_sent = False

        upi_match = _UPI_RE.search(combined)
        upi_ref = upi_match.group(1) if upi_match else None

        # Deduplicate within this PDF by UPI ref
        if upi_ref and upi_ref in seen_upis:
            continue
        if upi_ref:
            seen_upis.add(upi_ref)

        

        merchant_name, merchant_sub = _extra_merchant(combined)

    


        transactions.append(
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
    
    return transactions
