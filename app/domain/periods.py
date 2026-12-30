"""Report periods. Pure Python: no database."""

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"  # e.g. 2026-12


def get_month_bounds(month: str, business_timezone: ZoneInfo) -> tuple[datetime, datetime]:
    """"2026-12" -> (start, end) in UTC, for the month as people in the business see it.

    Start is included and end is not: start <= moment < end. With Indian time,
    December 2026 runs from 30 Nov 18:30 UTC to 31 Dec 18:30 UTC.
    """
    if not re.match(MONTH_PATTERN, month):
        raise ValueError("month must look like 2026-12")
    year, month_number = int(month[:4]), int(month[5:])
    next_year, next_month_number = (year + 1, 1) if month_number == 12 else (year, month_number + 1)
    start = datetime(year, month_number, 1, tzinfo=business_timezone)
    end = datetime(next_year, next_month_number, 1, tzinfo=business_timezone)
    return start.astimezone(UTC), end.astimezone(UTC)
