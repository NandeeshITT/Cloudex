from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.domain.numbering import (
    format_invoice_number,
    format_order_number,
    get_financial_year,
)

IST = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2026, 12, 22, 10, 0, tzinfo=UTC), "2026-27"),
        (datetime(2027, 2, 1, 10, 0, tzinfo=UTC), "2026-27"),
        # 31 March 23:59 in India is still the old year.
        (datetime(2027, 3, 31, 18, 29, tzinfo=UTC), "2026-27"),
        # 1 April 00:30 in India is the new year, though it is still 31 March in UTC.
        (datetime(2027, 3, 31, 19, 0, tzinfo=UTC), "2027-28"),
        # The century rolls over correctly.
        (datetime(2099, 6, 1, tzinfo=UTC), "2099-00"),
    ],
    ids=["december", "february", "last minute of year", "first minute IST", "2099"],
)
def test_financial_year_uses_business_time(moment: datetime, expected: str) -> None:
    assert get_financial_year(moment, IST) == expected


def test_invoice_number_format() -> None:
    assert format_invoice_number("2026-27", 1) == "INV/2627/000001"
    assert format_invoice_number("2027-28", 42) == "INV/2728/000042"


def test_invoice_number_fits_gst_limit_of_16_characters() -> None:
    assert len(format_invoice_number("2026-27", 9_999_999)) == 16


def test_order_number_format() -> None:
    assert format_order_number(123) == "ORD/000123"


# --- bad input is refused, not turned into a wrong number ---


def test_financial_year_needs_a_time_zone() -> None:
    with pytest.raises(ValueError, match="time zone"):
        get_financial_year(datetime(2027, 3, 31, 19, 0), IST)


@pytest.mark.parametrize("period", ["", "2026", "26-27", "2026/27", "2026-2027", "2026-27 "])
def test_invoice_number_refuses_a_bad_financial_year(period: str) -> None:
    with pytest.raises(ValueError, match="period"):
        format_invoice_number(period, 1)


@pytest.mark.parametrize("number", [0, -5, 10_000_000], ids=["zero", "negative", "over 16 characters"])
def test_invoice_number_refuses_numbers_out_of_range(number: int) -> None:
    with pytest.raises(ValueError, match="invoice number"):
        format_invoice_number("2026-27", number)


@pytest.mark.parametrize("number", [0, -1])
def test_order_number_refuses_numbers_below_one(number: int) -> None:
    with pytest.raises(ValueError, match="order number"):
        format_order_number(number)
