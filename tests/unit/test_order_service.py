"""The order service's reaction when the database refuses a duplicate order."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.adapters.security import CurrentUser
from app.domain.enums import Role
from app.repositories.orders import OrderRow
from app.schemas.orders import OrderCreate
from app.services.orders import UNIQUE_CLIENT_ORDER, OrderService

CUSTOMER = SimpleNamespace(id=uuid.uuid4(), partner_id=None)
PRODUCT = SimpleNamespace(
    id=uuid.uuid4(), name="VPN", price_paise=100, allows_online=True, allows_offline=True, is_archived=False
)
SAVED_BY_OTHER_REQUEST = SimpleNamespace(id=uuid.uuid4())
ACTOR = CurrentUser(id=uuid.uuid4(), role=Role.CUSTOMER)


def build_integrity_error(constraint: str) -> IntegrityError:
    driver_error = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
    return IntegrityError("INSERT ...", {}, driver_error)  # type: ignore[arg-type]


class Session:
    def __init__(self, constraint: str) -> None:
        self.constraint = constraint
        self.rolled_back = False

    def commit(self) -> None:
        raise build_integrity_error(self.constraint)

    def rollback(self) -> None:
        self.rolled_back = True


class Orders:
    """Nothing found at first; after the failed save, the other request's order exists."""

    def __init__(self) -> None:
        self.lookups = 0

    def find_order_by_client_id(self, customer_id, client_order_id):
        self.lookups += 1
        return None if self.lookups == 1 else SAVED_BY_OTHER_REQUEST

    def add_order(self, order) -> None: ...

    def get_order(self, order_id, scope):
        return OrderRow(order=SimpleNamespace(id=order_id), customer_name="C", partner_name=None)


def service(session: Session) -> OrderService:
    return OrderService(
        session,  # type: ignore[arg-type]
        Orders(),  # type: ignore[arg-type]
        SimpleNamespace(get_products_by_id=lambda product_ids: {PRODUCT.id: PRODUCT}),  # type: ignore[arg-type]
        SimpleNamespace(get_customer_by_user=lambda user_id: CUSTOMER),  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        SimpleNamespace(create_payment=lambda order_id, amount: "pay_test"),  # type: ignore[arg-type]
        SimpleNamespace(record_action=lambda *args, **kwargs: None),  # type: ignore[arg-type]
    )


NEW_ORDER = OrderCreate(
    client_order_id=uuid.uuid4(),
    payment_mode="ONLINE",
    items=[{"product_id": PRODUCT.id, "quantity": 1}],
)


def test_simultaneous_duplicate_returns_the_order_the_other_request_saved() -> None:
    session = Session(UNIQUE_CLIENT_ORDER)

    placed_order = service(session).place_order(ACTOR, NEW_ORDER)

    assert session.rolled_back
    assert placed_order.created is False
    assert placed_order.row.order.id == SAVED_BY_OTHER_REQUEST.id


def test_other_database_errors_are_not_hidden() -> None:
    session = Session("ck_orders_total_positive")

    with pytest.raises(IntegrityError):
        service(session).place_order(ACTOR, NEW_ORDER)
    assert session.rolled_back
