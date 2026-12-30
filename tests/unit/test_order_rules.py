"""Order rules, without a database."""

import uuid
from itertools import product

import pytest

from app.domain.enums import OrderStatus, PaymentMode
from app.domain.errors import ConflictError
from app.domain.orders import (
    can_change_status,
    combine_order_lines,
    find_common_payment_modes,
    ensure_status_change,
    get_starting_status,
)

S = OrderStatus
ALLOWED = {
    (S.PENDING_PAYMENT, S.PAID),
    (S.PENDING_PAYMENT, S.FAILED),
    (S.PENDING_PAYMENT, S.CANCELLED),
    (S.PENDING_APPROVAL, S.PAID),
    (S.PENDING_APPROVAL, S.REJECTED),
    (S.PENDING_APPROVAL, S.CANCELLED),
}
EVERY_PAIR = list(product(OrderStatus, OrderStatus))  # 6 x 6 = 36 combinations


@pytest.mark.parametrize(("current", "new"), sorted(ALLOWED))
def test_allowed_changes_pass(current: OrderStatus, new: OrderStatus) -> None:
    assert can_change_status(current, new)
    ensure_status_change(current, new)  # does not raise


@pytest.mark.parametrize(
    ("current", "new"), [pair for pair in EVERY_PAIR if pair not in ALLOWED]
)
def test_every_other_change_is_refused(current: OrderStatus, new: OrderStatus) -> None:
    assert not can_change_status(current, new)
    with pytest.raises(ConflictError) as caught:
        ensure_status_change(current, new)
    assert caught.value.code == "INVALID_STATUS_CHANGE"


def test_finished_orders_can_never_change() -> None:
    for finished in (S.PAID, S.FAILED, S.REJECTED, S.CANCELLED):
        assert not any(can_change_status(finished, new) for new in OrderStatus)


def test_starting_status_depends_on_payment_mode() -> None:
    assert get_starting_status(PaymentMode.ONLINE) is S.PENDING_PAYMENT
    assert get_starting_status(PaymentMode.OFFLINE) is S.PENDING_APPROVAL


def test_repeated_products_are_combined_in_first_seen_order() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()

    assert list(combine_order_lines([(a, 1), (b, 2), (a, 2)]).items()) == [(a, 3), (b, 2)]


ON, OFF = PaymentMode.ONLINE, PaymentMode.OFFLINE


@pytest.mark.parametrize(
    ("per_product", "expected"),
    [
        ([{ON, OFF}, {ON}], {ON}),
        ([{ON, OFF}, {ON, OFF}], {ON, OFF}),
        ([{ON}, {OFF}], set()),
        ([{OFF}], {OFF}),
    ],
    ids=["one product online only", "both allow both", "no mode in common", "single product"],
)
def test_common_payment_modes_is_the_intersection(per_product, expected) -> None:
    assert find_common_payment_modes(per_product) == expected
