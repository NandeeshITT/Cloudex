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

ALLOWED = {
    (OrderStatus.PENDING_PAYMENT, OrderStatus.PAID),
    (OrderStatus.PENDING_PAYMENT, OrderStatus.FAILED),
    (OrderStatus.PENDING_PAYMENT, OrderStatus.CANCELLED),
    (OrderStatus.PENDING_APPROVAL, OrderStatus.PAID),
    (OrderStatus.PENDING_APPROVAL, OrderStatus.REJECTED),
    (OrderStatus.PENDING_APPROVAL, OrderStatus.CANCELLED),
}
EVERY_PAIR = list(product(OrderStatus, OrderStatus))  # 6 x 6 = 36 combinations


@pytest.mark.parametrize(("current_status", "new_status"), sorted(ALLOWED))
def test_allowed_changes_pass(current_status: OrderStatus, new_status: OrderStatus) -> None:
    assert can_change_status(current_status, new_status)
    ensure_status_change(current_status, new_status)  # does not raise


@pytest.mark.parametrize(
    ("current_status", "new_status"), [pair for pair in EVERY_PAIR if pair not in ALLOWED]
)
def test_every_other_change_is_refused(current_status: OrderStatus, new_status: OrderStatus) -> None:
    assert not can_change_status(current_status, new_status)
    with pytest.raises(ConflictError) as caught:
        ensure_status_change(current_status, new_status)
    assert caught.value.code == "INVALID_STATUS_CHANGE"


def test_finished_orders_can_never_change() -> None:
    for finished in (OrderStatus.PAID, OrderStatus.FAILED, OrderStatus.REJECTED, OrderStatus.CANCELLED):
        assert not any(can_change_status(finished, new_status) for new_status in OrderStatus)


def test_starting_status_depends_on_payment_mode() -> None:
    assert get_starting_status(PaymentMode.ONLINE) is OrderStatus.PENDING_PAYMENT
    assert get_starting_status(PaymentMode.OFFLINE) is OrderStatus.PENDING_APPROVAL


def test_repeated_products_are_combined_in_first_seen_order() -> None:
    first_product_id, second_product_id = uuid.uuid4(), uuid.uuid4()

    assert list(
        combine_order_lines([(first_product_id, 1), (second_product_id, 2), (first_product_id, 2)]).items()
    ) == [(first_product_id, 3), (second_product_id, 2)]


ONLINE, OFFLINE = PaymentMode.ONLINE, PaymentMode.OFFLINE


@pytest.mark.parametrize(
    ("modes_per_product", "expected"),
    [
        ([{ONLINE, OFFLINE}, {ONLINE}], {ONLINE}),
        ([{ONLINE, OFFLINE}, {ONLINE, OFFLINE}], {ONLINE, OFFLINE}),
        ([{ONLINE}, {OFFLINE}], set()),
        ([{OFFLINE}], {OFFLINE}),
    ],
    ids=["one product online only", "both allow both", "no mode in common", "single product"],
)
def test_common_payment_modes_is_the_intersection(modes_per_product, expected) -> None:
    assert find_common_payment_modes(modes_per_product) == expected
