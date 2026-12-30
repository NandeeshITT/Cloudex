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
    def add_partner(self, partner: Partner) -> None: ...

    def get_partner(self, partner_id: uuid.UUID) -> Partner | None: ...

    def get_partner_by_user(self, user_id: uuid.UUID) -> Partner | None: ...

    def list_partners(self, limit: int, offset: int) -> list[PartnerRow]: ...

    def get_partner_row(self, partner_id: uuid.UUID) -> PartnerRow | None: ...


class CustomerRepository(Protocol):
    def add_customer(self, customer: Customer) -> None: ...

    def get_customer_by_user(self, user_id: uuid.UUID) -> Customer | None: ...

    def list_customers(
        self, partner_id: uuid.UUID | None, limit: int, offset: int
    ) -> list[CustomerRow]: ...

    def get_customer_row(self, customer_id: uuid.UUID) -> CustomerRow | None: ...


class SqlPartnerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_partner(self, partner: Partner) -> None:
        self._session.add(partner)

    def get_partner(self, partner_id: uuid.UUID) -> Partner | None:
        return self._session.get(Partner, partner_id)

    def get_partner_by_user(self, user_id: uuid.UUID) -> Partner | None:
        return self._session.scalar(select(Partner).where(Partner.user_id == user_id))

    def list_partners(self, limit: int, offset: int) -> list[PartnerRow]:
        query = self._build_partner_query().limit(limit).offset(offset)
        return [PartnerRow(*result) for result in self._session.execute(query)]

    def get_partner_row(self, partner_id: uuid.UUID) -> PartnerRow | None:
        result = self._session.execute(self._build_partner_query().where(Partner.id == partner_id)).first()
        return PartnerRow(*result) if result else None

    @staticmethod
    def _build_partner_query():
        customer_count = (
            select(func.count(Customer.id))
            .where(Customer.partner_id == Partner.id)
            .scalar_subquery()
        )
        return (
            select(Partner, User, customer_count)
            .join(User, User.id == Partner.user_id)
            # Names can repeat, so the id keeps the order the same on every page.
            .order_by(User.full_name, Partner.id)
        )


class SqlCustomerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_customer(self, customer: Customer) -> None:
        self._session.add(customer)

    def get_customer_by_user(self, user_id: uuid.UUID) -> Customer | None:
        return self._session.scalar(select(Customer).where(Customer.user_id == user_id))

    def list_customers(
        self, partner_id: uuid.UUID | None, limit: int, offset: int
    ) -> list[CustomerRow]:
        """All customers, or only one partner's when partner_id is given."""
        query = self._build_customer_query().limit(limit).offset(offset)
        if partner_id is not None:
            query = query.where(Customer.partner_id == partner_id)
        return [CustomerRow(*result) for result in self._session.execute(query)]

    def get_customer_row(self, customer_id: uuid.UUID) -> CustomerRow | None:
        result = self._session.execute(self._build_customer_query().where(Customer.id == customer_id)).first()
        return CustomerRow(*result) if result else None

    @staticmethod
    def _build_customer_query():
        partner_user = aliased(User)
        return (
            select(Customer, User, partner_user.full_name)
            .join(User, User.id == Customer.user_id)
            .outerjoin(Partner, Partner.id == Customer.partner_id)
            .outerjoin(partner_user, partner_user.id == Partner.user_id)
            .order_by(User.full_name, Customer.id)
        )
