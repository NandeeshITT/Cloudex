"""Partners and customers, each with their own login account."""

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser, hash_password
from app.db.errors import get_broken_constraint_name
from app.db.models import Customer, Partner, User
from app.domain.enums import AuditAction, Role
from app.domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleViolationError,
)
from app.repositories.audit import AuditRepository
from app.repositories.partners import (
    CustomerRepository,
    CustomerRow,
    PartnerRepository,
    PartnerRow,
)
from app.repositories.users import UserRepository
from app.schemas.accounts import CustomerCreate, NewAccount, PartnerCreate

UNIQUE_EMAIL = "uq_users_email"


def _build_email_taken_error() -> ConflictError:
    return ConflictError("EMAIL_TAKEN", "An account with this email already exists")


class AccountService:
    def __init__(
        self,
        session: Session,
        users: UserRepository,
        partners: PartnerRepository,
        customers: CustomerRepository,
        audit: AuditRepository,
    ) -> None:
        self._session = session
        self._users = users
        self._partners = partners
        self._customers = customers
        self._audit = audit

    # --- partners (admin only; the API checks the role) ---

    def create_partner(self, actor: CurrentUser, data: PartnerCreate) -> PartnerRow:
        user = self._add_user(data, Role.PARTNER)
        partner = Partner(
            id=uuid.uuid4(),
            user=user,
            commission_bps=data.commission_bps,
            address=data.address,
        )
        self._partners.add_partner(partner)
        self._audit.record_action(
            actor.id,
            AuditAction.PARTNER_CREATED,
            "partner",
            partner.id,
            {
                "email": user.email,
                "full_name": user.full_name,
                "commission_bps": data.commission_bps,
                "address": data.address,
            },
        )
        self._commit()
        return self._get_partner_row(partner.id)

    def list_partners(self, limit: int, offset: int) -> list[PartnerRow]:
        return self._partners.list_partners(limit, offset)

    def change_commission(
        self, actor: CurrentUser, partner_id: uuid.UUID, commission_bps: int
    ) -> PartnerRow:
        """Only future invoices use the new rate: old commission entries stored their own."""
        partner = self._partners.get_partner(partner_id)
        if partner is None:
            raise NotFoundError("PARTNER_NOT_FOUND", "Partner does not exist")
        if partner.commission_bps != commission_bps:
            self._audit.record_action(
                actor.id,
                AuditAction.PARTNER_COMMISSION_CHANGED,
                "partner",
                partner.id,
                {"from_bps": partner.commission_bps, "to_bps": commission_bps},
            )
            partner.commission_bps = commission_bps
            self._commit()
        return self._get_partner_row(partner.id)

    # --- customers (admin or partner) ---

    def create_customer(self, actor: CurrentUser, data: CustomerCreate) -> CustomerRow:
        partner_id = self._choose_partner_for_new_customer(actor, data.partner_id)
        user = self._add_user(data, Role.CUSTOMER)
        customer = Customer(
            id=uuid.uuid4(),
            user=user,
            partner_id=partner_id,
            billing_address=data.billing_address,
        )
        self._customers.add_customer(customer)
        self._audit.record_action(
            actor.id,
            AuditAction.CUSTOMER_CREATED,
            "customer",
            customer.id,
            {
                "email": user.email,
                "full_name": user.full_name,
                "partner_id": str(partner_id) if partner_id else None,
            },
        )
        self._commit()
        customer_row = self._customers.get_customer_row(customer.id)
        assert customer_row is not None  # just saved in this request
        return customer_row

    def list_customers(self, actor: CurrentUser, limit: int, offset: int) -> list[CustomerRow]:
        """Admins see everyone. Partners see only their own customers."""
        if actor.role is Role.ADMIN:
            return self._customers.list_customers(None, limit, offset)
        return self._customers.list_customers(self._get_own_partner(actor).id, limit, offset)

    # --- helpers ---

    def _choose_partner_for_new_customer(
        self, actor: CurrentUser, requested_partner_id: uuid.UUID | None
    ) -> uuid.UUID | None:
        """Who the new customer belongs to. Decided by the caller's token, never by the body."""
        if actor.role is Role.PARTNER:
            if requested_partner_id is not None:
                raise RuleViolationError(
                    "PARTNER_ID_NOT_ALLOWED",
                    "Partners cannot choose a partner: new customers are always yours",
                )
            return self._get_own_partner(actor).id
        if requested_partner_id is not None and self._partners.get_partner(requested_partner_id) is None:
            raise NotFoundError("PARTNER_NOT_FOUND", "Partner does not exist")
        return requested_partner_id  # None means a direct customer of the admin

    def _get_own_partner(self, actor: CurrentUser) -> Partner:
        partner = self._partners.get_partner_by_user(actor.id)
        if partner is None:
            # A PARTNER login without a partner record: should never happen.
            raise PermissionDeniedError("FORBIDDEN", "No partner record for this account")
        return partner

    def _add_user(self, data: NewAccount, role: Role) -> User:
        if self._users.get_user_by_email(data.email) is not None:
            raise _build_email_taken_error()
        user = User(
            id=uuid.uuid4(),
            email=data.email,
            password_hash=hash_password(data.password),
            full_name=data.full_name,
            role=role,
        )
        self._users.add_user(user)
        return user

    def _get_partner_row(self, partner_id: uuid.UUID) -> PartnerRow:
        partner_row = self._partners.get_partner_row(partner_id)
        assert partner_row is not None  # just saved in this request
        return partner_row

    def _commit(self) -> None:
        """Save the account, its profile and the audit entry together, or nothing."""
        try:
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            # Two requests with the same email passed the check at the same moment.
            if get_broken_constraint_name(error) == UNIQUE_EMAIL:
                raise _build_email_taken_error() from error
            raise
