"""Partner and customer queries."""

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.db.models import Customer, Partner, User


@dataclass(frozen=True)
class PartnerRow:
    partner: Partner
    user: User
    customer_count: int


@dataclass(frozen=True)
class CustomerRow:
    customer: Customer
    user: User
    partner_name: str | None


class PartnerRepository(Protocol):
    def add(self, partner: Partner) -> None: ...

    def get(self, partner_id: uuid.UUID) -> Partner | None: ...

    def get_by_user(self, user_id: uuid.UUID) -> Partner | None: ...

    def list(self) -> list[PartnerRow]: ...

    def row(self, partner_id: uuid.UUID) -> PartnerRow | None: ...


class CustomerRepository(Protocol):
    def add(self, customer: Customer) -> None: ...

    def get_by_user(self, user_id: uuid.UUID) -> Customer | None: ...

    def list(self, partner_id: uuid.UUID | None) -> list[CustomerRow]: ...

    def row(self, customer_id: uuid.UUID) -> CustomerRow | None: ...


class SqlPartnerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, partner: Partner) -> None:
        self._session.add(partner)

    def get(self, partner_id: uuid.UUID) -> Partner | None:
        return self._session.get(Partner, partner_id)

    def get_by_user(self, user_id: uuid.UUID) -> Partner | None:
        return self._session.scalar(select(Partner).where(Partner.user_id == user_id))

    def list(self) -> list[PartnerRow]:
        return [PartnerRow(*result) for result in self._session.execute(self._query())]

    def row(self, partner_id: uuid.UUID) -> PartnerRow | None:
        result = self._session.execute(self._query().where(Partner.id == partner_id)).first()
        return PartnerRow(*result) if result else None

    @staticmethod
    def _query():
        customer_count = (
            select(func.count(Customer.id))
            .where(Customer.partner_id == Partner.id)
            .scalar_subquery()
        )
        return (
            select(Partner, User, customer_count)
            .join(User, User.id == Partner.user_id)
            .order_by(User.full_name)
        )


class SqlCustomerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, customer: Customer) -> None:
        self._session.add(customer)

    def get_by_user(self, user_id: uuid.UUID) -> Customer | None:
        return self._session.scalar(select(Customer).where(Customer.user_id == user_id))

    def list(self, partner_id: uuid.UUID | None) -> list[CustomerRow]:
        """All customers, or only one partner's when partner_id is given."""
        query = self._query()
        if partner_id is not None:
            query = query.where(Customer.partner_id == partner_id)
        return [CustomerRow(*result) for result in self._session.execute(query)]

    def row(self, customer_id: uuid.UUID) -> CustomerRow | None:
        result = self._session.execute(self._query().where(Customer.id == customer_id)).first()
        return CustomerRow(*result) if result else None

    @staticmethod
    def _query():
        partner_user = aliased(User)
        return (
            select(Customer, User, partner_user.full_name)
            .join(User, User.id == Customer.user_id)
            .outerjoin(Partner, Partner.id == Customer.partner_id)
            .outerjoin(partner_user, partner_user.id == Partner.user_id)
            .order_by(User.full_name)
        )
