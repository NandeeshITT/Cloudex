"""Readable numbers for orders and invoices. Pure functions, no database."""

from datetime import datetime
from zoneinfo import ZoneInfo


def financial_year(moment: datetime, business_timezone: ZoneInfo) -> str:
    """Indian financial year (April to March) as "2026-27", in local business time."""
    local = moment.astimezone(business_timezone)
    start_year = local.year if local.month >= 4 else local.year - 1
    return f"{start_year}-{(start_year + 1) % 100:02d}"


def format_invoice_number(period: str, number: int) -> str:
    """"2026-27", 1 -> "INV/2627/000001": at most 16 characters, as GST requires."""
    short_period = period[2:4] + period[5:7]
    return f"INV/{short_period}/{number:06d}"


def format_order_number(number: int) -> str:
    return f"ORD/{number:06d}"
