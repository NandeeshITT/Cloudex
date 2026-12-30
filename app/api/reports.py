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


def _build_report_service(
    session: SessionDep, settings: Annotated[Settings, Depends(get_settings)]
) -> ReportService:
    return ReportService(
        SqlReportRepository(session),
        SqlCustomerRepository(session),
        SqlPartnerRepository(session),
        ZoneInfo(settings.business_timezone),
    )


ServiceDep = Annotated[ReportService, Depends(_build_report_service)]


@router.get("/revenue")
def get_revenue_report(month: Month, _: AdminDep, service: ServiceDep) -> RevenueReport:
    return service.build_revenue_report(month)


@router.get("/commission")
def get_commission_report(
    month: Month,
    user: Annotated[CurrentUser, Depends(require_role(Role.ADMIN, Role.PARTNER))],
    service: ServiceDep,
    partner_id: uuid.UUID | None = None,
) -> CommissionReport:
    return service.build_commission_report(user, month, partner_id)


@router.get("/spend")
def get_spend_report(
    user: Annotated[CurrentUser, Depends(require_role(Role.CUSTOMER))],
    service: ServiceDep,
    month: Annotated[
        str | None, Query(pattern=MONTH_PATTERN, description="Like 2026-12. Leave out for all time.")
    ] = None,
) -> SpendReport:
    return service.build_spend_report(user, month)
