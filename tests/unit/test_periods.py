from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.domain.periods import get_month_bounds

IST = ZoneInfo("Asia/Kolkata")


def test_december_in_indian_time() -> None:
    start, end = get_month_bounds("2026-12", IST)

    assert start == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
    assert end == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


def test_december_rolls_over_into_the_next_year() -> None:
    _, end = get_month_bounds("2026-12", IST)
    january_start, _ = get_month_bounds("2027-01", IST)

    assert end == january_start  # no gap and no overlap between months


@pytest.mark.parametrize(
    ("moment", "month"),
    [
        (datetime(2026, 12, 31, 18, 29, tzinfo=UTC), "2026-12"),  # 23:59 on 31 Dec IST
        (datetime(2026, 12, 31, 18, 30, tzinfo=UTC), "2027-01"),  # exactly midnight IST
        (datetime(2026, 12, 31, 19, 0, tzinfo=UTC), "2027-01"),  # 00:30 on 1 Jan IST
    ],
)
def test_each_moment_falls_in_exactly_one_month(moment: datetime, month: str) -> None:
    start, end = get_month_bounds(month, IST)

    assert start <= moment < end


@pytest.mark.parametrize("text", ["2026-13", "2026-00", "26-12", "2026/12", "december"])
def test_bad_months_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        get_month_bounds(text, IST)
