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
        sales_rows = self._reports.get_sales_by_partner(start, end)
        direct_sales = next((sales_row for sales_row in sales_rows if sales_row.partner_id is None), None)
        partners = [
            PartnerSales(
                partner_id=sales_row.partner_id,
                partner_name=sales_row.partner_name or "",
                invoice_count=sales_row.invoice_count,
                total_paise=sales_row.total_paise,
                commission_paise=sales_row.commission_paise,
                net_paise=sales_row.total_paise - sales_row.commission_paise,
            )
            for sales_row in sales_rows
            if sales_row.partner_id is not None
        ]
        total_paise = sum(sales_row.total_paise for sales_row in sales_rows)
        commission_paise = sum(sales_row.commission_paise for sales_row in sales_rows)
        return RevenueReport(
            month=month,
            invoice_count=sum(sales_row.invoice_count for sales_row in sales_rows),
            total_paise=total_paise,
            commission_paise=commission_paise,
            net_paise=total_paise - commission_paise,
            direct=DirectSales(
                invoice_count=direct_sales.invoice_count if direct_sales else 0,
                total_paise=direct_sales.total_paise if direct_sales else 0,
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

        partner_row = self._partners.get_partner_row(partner_id)
        if partner_row is None:
            raise NotFoundError("PARTNER_NOT_FOUND", "Partner does not exist")
        start, end = get_month_bounds(month, self._timezone)
        entries = self._reports.get_commission_entries(partner_id, start, end)
        return CommissionReport(
            month=month,
            partner_id=partner_id,
            partner_name=partner_row.user.full_name,
            month_total_paise=sum(entry.amount_paise for entry in entries),
            all_time_total_paise=self._reports.get_all_time_commission(partner_id),
            entries=[
                CommissionLine(
                    invoice_number=entry.invoice_number,
                    issued_at=entry.issued_at,
                    invoice_total_paise=entry.invoice_total_paise,
                    commission_bps=entry.commission_bps,
                    amount_paise=entry.amount_paise,
                )
                for entry in entries
            ],
        )

    def build_spend_report(self, actor: CurrentUser, month: str | None = None) -> SpendReport:
        """A customer's own spending: all time, or one month (Indian time)."""
        customer = self._customers.get_customer_by_user(actor.id)
        if customer is None:
            raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")
        period = get_month_bounds(month, self._timezone) if month else None
        invoice_count, total_paise = self._reports.get_customer_spend(customer.id, period)
        return SpendReport(
            month=month,
            invoice_count=invoice_count,
            total_spent_paise=total_paise,
            products=[
                ProductSpend(
                    product_id=product.product_id,
                    product_name=product.product_name,
                    quantity=product.quantity,
                    total_paise=product.total_paise,
                )
                for product in self._reports.get_products_bought(customer.id, period)
            ],
        )
