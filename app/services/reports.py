"""Monthly revenue, partner commission and customer spend."""

import uuid
from zoneinfo import ZoneInfo

from app.adapters.security import CurrentUser
from app.domain.enums import Role
from app.domain.errors import NotFoundError, PermissionDeniedError, RuleViolationError
from app.domain.periods import get_month_bounds
from app.repositories.partners import CustomerRepository, PartnerRepository
from app.repositories.reports import ReportRepository
from app.schemas.reports import (
    CommissionLine,
    CommissionReport,
    DirectSales,
    PartnerSales,
    ProductSpend,
    RevenueReport,
    SpendReport,
)


class ReportService:
    def __init__(
        self,
        reports: ReportRepository,
        customers: CustomerRepository,
        partners: PartnerRepository,
        business_timezone: ZoneInfo,
    ) -> None:
        self._reports = reports
        self._customers = customers
        self._partners = partners
        self._timezone = business_timezone

    def build_revenue_report(self, month: str) -> RevenueReport:
        """Admin: the month's invoices, split into direct sales and each partner."""
        start, end = get_month_bounds(month, self._timezone)
        rows = self._reports.get_sales_by_partner(start, end)
        direct = next((r for r in rows if r.partner_id is None), None)
        partners = [
            PartnerSales(
                partner_id=r.partner_id,
                partner_name=r.partner_name or "",
                invoice_count=r.invoice_count,
                total_paise=r.total_paise,
                commission_paise=r.commission_paise,
                net_paise=r.total_paise - r.commission_paise,
            )
            for r in rows
            if r.partner_id is not None
        ]
        total = sum(r.total_paise for r in rows)
        commission = sum(r.commission_paise for r in rows)
        return RevenueReport(
            month=month,
            invoice_count=sum(r.invoice_count for r in rows),
            total_paise=total,
            commission_paise=commission,
            net_paise=total - commission,
            direct=DirectSales(
                invoice_count=direct.invoice_count if direct else 0,
                total_paise=direct.total_paise if direct else 0,
            ),
            partners=partners,
        )

    def build_commission_report(self, actor: CurrentUser, month: str, partner_id: uuid.UUID | None) -> CommissionReport:
        """Partners see their own. Admins choose a partner."""
        if actor.role is Role.PARTNER:
            if partner_id is not None:
                raise RuleViolationError(
                    "PARTNER_ID_NOT_ALLOWED", "Partners see only their own commission"
                )
            partner = self._partners.get_partner_by_user(actor.id)
            if partner is None:
                raise PermissionDeniedError("FORBIDDEN", "No partner record for this account")
            partner_id = partner.id
        elif partner_id is None:
            raise RuleViolationError("PARTNER_ID_REQUIRED", "Choose a partner with partner_id")

        row = self._partners.get_partner_row(partner_id)
        if row is None:
            raise NotFoundError("PARTNER_NOT_FOUND", "Partner does not exist")
        start, end = get_month_bounds(month, self._timezone)
        entries = self._reports.get_commission_entries(partner_id, start, end)
        return CommissionReport(
            month=month,
            partner_id=partner_id,
            partner_name=row.user.full_name,
            month_total_paise=sum(e.amount_paise for e in entries),
            all_time_total_paise=self._reports.get_all_time_commission(partner_id),
            entries=[
                CommissionLine(
                    invoice_number=e.invoice_number,
                    issued_at=e.issued_at,
                    invoice_total_paise=e.invoice_total_paise,
                    commission_bps=e.commission_bps,
                    amount_paise=e.amount_paise,
                )
                for e in entries
            ],
        )

    def build_spend_report(self, actor: CurrentUser, month: str | None = None) -> SpendReport:
        """A customer's own spending: all time, or one month (Indian time)."""
        customer = self._customers.get_customer_by_user(actor.id)
        if customer is None:
            raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")
        period = get_month_bounds(month, self._timezone) if month else None
        count, total = self._reports.get_customer_spend(customer.id, period)
        return SpendReport(
            month=month,
            invoice_count=count,
            total_spent_paise=total,
            products=[
                ProductSpend(
                    product_id=p.product_id,
                    product_name=p.product_name,
                    quantity=p.quantity,
                    total_paise=p.total_paise,
                )
                for p in self._reports.get_products_bought(customer.id, period)
            ],
        )
