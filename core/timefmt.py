"""Bangladesh Standard Time (Asia/Dhaka, UTC+6 — no DST) helpers, 12-hour clock."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

# Bangladesh has observed UTC+6 year-round since 2009 (no daylight saving).
DHAKA_TZ = timezone(timedelta(hours=6), name="Asia/Dhaka")

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def fmt_time_12h(value: Any) -> str:
    """Format a 24-hour 'HH:MM' (or 'HH:MM:SS') string as 12-hour clock, e.g. '16:50' -> '4:50 PM'."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    parts = s.split(":")
    try:
        hour = int(parts[0][-2:]) if len(parts) > 1 else int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return s
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return s
    suffix = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    return f"{h12}:{minute:02d} {suffix}"


def time_to_minutes(value: Any) -> Optional[int]:
    """Parse a 24-hour 'HH:MM' (or 'H:MM:SS') string into minutes since midnight."""
    if value is None:
        return None
    parts = str(value).strip().split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def dhaka_dt(ms: Optional[int]) -> Optional[datetime]:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=DHAKA_TZ)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def fmt_time_ms(ms: Optional[int], seconds: bool = False) -> str:
    """Format epoch milliseconds in Dhaka 12-hour clock, e.g. '4:50 PM'."""
    dt = dhaka_dt(ms)
    if dt is None:
        return "—"
    suffix = "AM" if dt.hour < 12 else "PM"
    h12 = dt.hour % 12 or 12
    if seconds:
        return f"{h12}:{dt.minute:02d}:{dt.second:02d} {suffix}"
    return f"{h12}:{dt.minute:02d} {suffix}"


def fmt_date_en(value: Any) -> str:
    """Format 'YYYY-MM-DD' as 'Sat, 19 Dec 2026'. Returns the input when unparseable."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    try:
        d = date.fromisoformat(s[:10])
    except ValueError:
        return s
    return f"{_WEEKDAYS[d.weekday()]}, {d.day} {_MONTHS[d.month - 1]} {d.year}"


def fmt_date_ms(ms: Optional[int]) -> str:
    """Format epoch milliseconds as a Dhaka calendar date, e.g. 'Sat, 19 Dec 2026'."""
    dt = dhaka_dt(ms)
    if dt is None:
        return "—"
    return f"{_WEEKDAYS[dt.weekday()]}, {dt.day} {_MONTHS[dt.month - 1]} {dt.year}"


def fmt_datetime_ms(ms: Optional[int]) -> str:
    """Format epoch milliseconds in Dhaka: 'Sat, 19 Dec 2026, 4:50 PM'."""
    dt = dhaka_dt(ms)
    if dt is None:
        return "—"
    return f"{fmt_date_ms(ms)}, {fmt_time_ms(ms)}"
