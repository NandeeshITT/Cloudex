"""Partner and customer endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.adapters.security import CurrentUser
from app.api.dependencies import AdminDep, SessionDep, require_role
from app.domain.enums import Role
from app.repositories.audit import SqlAuditRepository
from app.repositories.partners import (
    CustomerRow,
    PartnerRow,
    SqlCustomerRepository,
    SqlPartnerRepository,
)
from app.repositories.users import SqlUserRepository
from app.schemas.accounts import (
    CommissionUpdate,
    CustomerCreate,
    CustomerOut,
    PartnerCreate,
    PartnerOut,
)
from app.services.accounts import AccountService

partners_router = APIRouter(prefix="/api/partners", tags=["partners"])
customers_router = APIRouter(prefix="/api/customers", tags=["customers"])

AdminOrPartnerDep = Annotated[CurrentUser, Depends(require_role(Role.ADMIN, Role.PARTNER))]


def _build_account_service(session: SessionDep) -> AccountService:
    return AccountService(
        session,
        SqlUserRepository(session),
        SqlPartnerRepository(session),
        SqlCustomerRepository(session),
        SqlAuditRepository(session),
    )


ServiceDep = Annotated[AccountService, Depends(_build_account_service)]


def _build_partner_response(row: PartnerRow) -> PartnerOut:
    return PartnerOut(
        id=row.partner.id,
        email=row.user.email,
        full_name=row.user.full_name,
        commission_bps=row.partner.commission_bps,
        address=row.partner.address,
        customer_count=row.customer_count,
        created_at=row.partner.created_at,
    )


def _build_customer_response(row: CustomerRow) -> CustomerOut:
    return CustomerOut(
        id=row.customer.id,
        email=row.user.email,
        full_name=row.user.full_name,
        billing_address=row.customer.billing_address,
        partner_id=row.customer.partner_id,
        partner_name=row.partner_name,
        created_at=row.customer.created_at,
    )


@partners_router.post("", status_code=status.HTTP_201_CREATED)
def create_partner(body: PartnerCreate, admin: AdminDep, service: ServiceDep) -> PartnerOut:
    return _build_partner_response(service.create_partner(admin, body))


@partners_router.get("")
def list_partners(
    _: AdminDep,
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PartnerOut]:
    return [_build_partner_response(row) for row in service.list_partners(limit, offset)]


@partners_router.patch("/{partner_id}/commission")
def change_commission(
    partner_id: uuid.UUID, body: CommissionUpdate, admin: AdminDep, service: ServiceDep
) -> PartnerOut:
    return _build_partner_response(service.change_commission(admin, partner_id, body.commission_bps))


@customers_router.post("", status_code=status.HTTP_201_CREATED)
def create_customer(
    body: CustomerCreate, user: AdminOrPartnerDep, service: ServiceDep
) -> CustomerOut:
    return _build_customer_response(service.create_customer(user, body))


@customers_router.get("")
def list_customers(
    user: AdminOrPartnerDep,
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CustomerOut]:
    return [_build_customer_response(row) for row in service.list_customers(user, limit, offset)]
