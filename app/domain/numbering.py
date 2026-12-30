"""Readable numbers for orders and invoices. Pure functions, no database."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

FINANCIAL_YEAR_PATTERN = r"\d{4}-\d{2}"  # e.g. 2026-27
MAX_INVOICE_NUMBER = 9_999_999  # one more would pass GST's 16-character limit


def get_financial_year(moment: datetime, business_timezone: ZoneInfo) -> str:
    """Indian financial year (April to March) as "2026-27", in local business time."""
    if moment.tzinfo is None:
        # Python would assume this computer's time zone, and could pick the wrong year.
        raise ValueError("moment must have a time zone")
    local_time = moment.astimezone(business_timezone)
    start_year = local_time.year if local_time.month >= 4 else local_time.year - 1
    return f"{start_year}-{(start_year + 1) % 100:02d}"


def format_invoice_number(period: str, number: int) -> str:
    """"2026-27", 1 -> "INV/2627/000001": at most 16 characters, as GST requires."""
    if not re.fullmatch(FINANCIAL_YEAR_PATTERN, period):
        raise ValueError("period must look like 2026-27")
    if not 1 <= number <= MAX_INVOICE_NUMBER:
        raise ValueError(f"invoice number must be between 1 and {MAX_INVOICE_NUMBER}")
    short_period = period[2:4] + period[5:7]
    return f"INV/{short_period}/{number:06d}"


def format_order_number(number: int) -> str:
    if number < 1:
        raise ValueError("order number must be 1 or more")
    return f"ORD/{number:06d}"
