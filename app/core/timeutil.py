"""App-timezone-aware date/time helpers.

All user-facing date logic (month buckets, "today", statement timestamps)
runs in the app timezone (IST by default) regardless of where the server runs.
"""
from datetime import datetime, date
from zoneinfo import ZoneInfo
from app.core.config import settings

APP_TZ = ZoneInfo(settings.app_timezone)


def now_app() -> datetime:
    """Current time as an aware datetime in the app timezone."""
    return datetime.now(APP_TZ)


def today_app() -> date:
    """Current date in the app timezone."""
    return now_app().date()


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    """[start, end) of a calendar month as aware datetimes in the app timezone."""
    start = datetime(year, month, 1, tzinfo=APP_TZ)
    end = datetime(year + 1, 1, 1, tzinfo=APP_TZ) if month == 12 else datetime(year, month + 1, 1, tzinfo=APP_TZ)
    return start, end
