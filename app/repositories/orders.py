"""Order queries. Every read takes a scope, so callers only ever see what they may see."""

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.db.models import Customer, Order, Partner, User


@dataclass(frozen=True)
class OrderScope:
    """Which orders a caller may see. Built from the token, never from the request."""

    customer_id: uuid.UUID | None = None  # a customer: only their orders
    partner_id: uuid.UUID | None = None  # a partner: only their customers' orders
    # Neither set: an admin, who sees every order.


@dataclass(frozen=True)
class OrderRow:
    order: Order
    customer_name: str
    partner_name: str | None


class OrderRepository(Protocol):
    def add_order(self, order: Order) -> None: ...

    def find_order_by_client_id(self, customer_id: uuid.UUID, client_order_id: uuid.UUID) -> Order | None: ...

    def get_order(self, order_id: uuid.UUID, scope: OrderScope) -> OrderRow | None: ...

    def get_order_for_update(self, order_id: uuid.UUID, scope: OrderScope) -> Order | None: ...

    def get_order_by_payment_reference_for_update(self, reference: str) -> Order | None: ...

    def list_orders(
        self, scope: OrderScope, status: str | None, limit: int, offset: int
    ) -> list[OrderRow]: ...


class SqlOrderRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_order(self, order: Order) -> None:
        self._session.add(order)

    def find_order_by_client_id(self, customer_id: uuid.UUID, client_order_id: uuid.UUID) -> Order | None:
        return self._session.scalar(
            select(Order).where(
                Order.customer_id == customer_id, Order.client_order_id == client_order_id
            )
        )

    def get_order(self, order_id: uuid.UUID, scope: OrderScope) -> OrderRow | None:
        query = self._build_order_query().options(selectinload(Order.items)).where(Order.id == order_id)
        result = self._session.execute(_limit_to_scope(query, scope)).first()
        return OrderRow(*result) if result else None

    def get_order_for_update(self, order_id: uuid.UUID, scope: OrderScope) -> Order | None:
        """Lock the order row until commit, so two changes to one order can't overlap."""
        query = _limit_to_scope(select(Order).where(Order.id == order_id), scope).with_for_update()
        return self._session.scalar(query)

    def get_order_by_payment_reference_for_update(self, reference: str) -> Order | None:
        """For gateway callbacks: find and lock the order the payment belongs to."""
        query = (
            select(Order)
            .where(Order.payment_reference == reference)
            .with_for_update()
            .execution_options(populate_existing=True)  # read its status after the lock
        )
        return self._session.scalar(query)

    def list_orders(
        self, scope: OrderScope, status: str | None, limit: int, offset: int
    ) -> list[OrderRow]:
        query = self._build_order_query().order_by(Order.number.desc()).limit(limit).offset(offset)
        if status is not None:
            query = query.where(Order.status == status)
        return [OrderRow(*result) for result in self._session.execute(_limit_to_scope(query, scope))]

    @staticmethod
    def _build_order_query() -> Select:
        customer_user = aliased(User)
        partner_user = aliased(User)
        return (
            select(Order, customer_user.full_name, partner_user.full_name)
            .join(Customer, Customer.id == Order.customer_id)
            .join(customer_user, customer_user.id == Customer.user_id)
            .outerjoin(Partner, Partner.id == Order.partner_id)
            .outerjoin(partner_user, partner_user.id == Partner.user_id)
        )


def _limit_to_scope(query: Select, scope: OrderScope) -> Select:
    if scope.customer_id is not None:
        return query.where(Order.customer_id == scope.customer_id)
    if scope.partner_id is not None:
        return query.where(Order.partner_id == scope.partner_id)
    return query
