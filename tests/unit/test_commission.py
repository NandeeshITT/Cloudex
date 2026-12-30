from datetime import UTC, datetime

import pytest

from app.adapters.clock import FixedClock
from app.domain.commission import calculate_commission


@pytest.mark.parametrize(
    ("subtotal", "commission_bps", "expected"),
    [
        (499_900, 1000, 49_990),  # 10% of Rs 4,999.00 = Rs 499.90
        (499_900, 725, 36_242),  # 7.25% = 36,242.75 paise, rounded down
        (100, 1, 0),  # 0.01% of Rs 1: less than a paisa
        (499_900, 0, 0),
        (499_900, 10_000, 499_900),  # 100%
    ],
)
def test_commission_is_rounded_down_to_whole_paise(subtotal: int, commission_bps: int, expected: int) -> None:
    assert calculate_commission(subtotal, commission_bps) == expected


@pytest.mark.parametrize(("subtotal", "commission_bps"), [(-1, 1000), (100, -1), (100, 10_001)])
def test_impossible_inputs_are_refused(subtotal: int, commission_bps: int) -> None:
    with pytest.raises(ValueError):
        calculate_commission(subtotal, commission_bps)


def test_fixed_clock_always_returns_its_moment() -> None:
    moment = datetime(2027, 3, 31, 19, 0, tzinfo=UTC)

    assert FixedClock(moment).now() == moment
