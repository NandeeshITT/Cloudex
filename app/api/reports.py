"""Report endpoints."""

import uuid
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query

from app.adapters.security import CurrentUser
from app.api.dependencies import AdminDep, SessionDep, require_role
from app.config import Settings, get_settings
from app.domain.enums import Role
from app.domain.periods import MONTH_PATTERN
from app.repositories.partners import SqlCustomerRepository, SqlPartnerRepository
from app.repositories.reports import SqlReportRepository
from app.schemas.reports import CommissionReport, RevenueReport, SpendReport
from app.services.reports import ReportService

router = APIRouter(prefix="/api/reports", tags=["reports"])

Month = Annotated[str, Query(pattern=MONTH_PATTERN, description="Like 2026-12, in Indian time")]


def _service(
    session: SessionDep, settings: Annotated[Settings, Depends(get_settings)]
) -> ReportService:
    return ReportService(
        SqlReportRepository(session),
        SqlCustomerRepository(session),
        SqlPartnerRepository(session),
        ZoneInfo(settings.business_timezone),
    )


ServiceDep = Annotated[ReportService, Depends(_service)]


@router.get("/revenue")
def revenue(month: Month, _: AdminDep, service: ServiceDep) -> RevenueReport:
    return service.revenue(month)


@router.get("/commission")
def commission(
    month: Month,
    user: Annotated[CurrentUser, Depends(require_role(Role.ADMIN, Role.PARTNER))],
    service: ServiceDep,
    partner_id: uuid.UUID | None = None,
) -> CommissionReport:
    return service.commission(user, month, partner_id)


@router.get("/spend")
def spend(
    user: Annotated[CurrentUser, Depends(require_role(Role.CUSTOMER))],
    service: ServiceDep,
    month: Annotated[
        str | None, Query(pattern=MONTH_PATTERN, description="Like 2026-12. Leave out for all time.")
    ] = None,
) -> SpendReport:
    return service.spend(user, month)
