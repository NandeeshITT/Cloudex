"""Reports drawn as framed pages, in the same style as the invoice."""

from typing import Any

from console.formatting import (
    EMPTY,
    BoxStyle,
    format_date,
    format_percent,
    format_rupees,
    build_month_heading,
)
from console.pages import build_columns, draw_frame, build_label_lines, build_title


def build_revenue_page(report: dict[str, Any], style: BoxStyle | None = None) -> str:
    month_name, date_range = build_month_heading(report["month"])
    body = build_title(f"REVENUE  {month_name}", date_range)
    body += build_label_lines([
        ("Invoices", str(report["invoice_count"])),
        ("Revenue", format_rupees(report["total_paise"])),
        ("Commission", format_rupees(report["commission_paise"])),
        ("Net", format_rupees(report["net_paise"])),
    ])
    body.append("")
    if report["invoice_count"] == 0:
        body += ["No invoices in this month.", ""]
        return draw_frame(body, style)

    direct_sales = report["direct"]
    rows = []
    if direct_sales["invoice_count"]:
        direct_total = format_rupees(direct_sales["total_paise"])
        rows.append(["Direct", str(direct_sales["invoice_count"]), direct_total, EMPTY, direct_total])
    rows += [
        [
            partner_sales["partner_name"],
            str(partner_sales["invoice_count"]),
            format_rupees(partner_sales["total_paise"]),
            format_rupees(partner_sales["commission_paise"]),
            format_rupees(partner_sales["net_paise"]),
        ]
        for partner_sales in report["partners"]
    ]
    total_row = ["Total", str(report["invoice_count"]), format_rupees(report["total_paise"]),
                 format_rupees(report["commission_paise"]), format_rupees(report["net_paise"])]
    body += build_columns(["Sold by", "Invoices", "Revenue", "Commission", "Net"], rows, total_row, style)
    body.append("")
    return draw_frame(body, style)


def build_commission_page(report: dict[str, Any], style: BoxStyle | None = None) -> str:
    month_name, date_range = build_month_heading(report["month"])
    body = build_title(f"COMMISSION  {month_name}", report["partner_name"], date_range)
    body += build_label_lines([
        ("This month", format_rupees(report["month_total_paise"])),
        ("All time", format_rupees(report["all_time_total_paise"])),
    ])
    body.append("")
    if not report["entries"]:
        body += ["No commission in this month.", ""]
        return draw_frame(body, style)
    rows = [
        [entry["invoice_number"], format_date(entry["issued_at"]), format_rupees(entry["invoice_total_paise"]),
         format_percent(entry["commission_bps"]), format_rupees(entry["amount_paise"])]
        for entry in report["entries"]
    ]
    body += build_columns(["Invoice", "Issued", "Invoice total", "Rate", "Commission"], rows, style=style)
    body.append("")
    return draw_frame(body, style)


def build_spend_page(report: dict[str, Any], style: BoxStyle | None = None) -> str:
    month = report.get("month")
    if month:
        month_name, date_range = build_month_heading(month)
        body = build_title(f"YOUR SPENDING  {month_name}", date_range)
    else:
        body = build_title("YOUR SPENDING  ALL TIME")
    body += build_label_lines([
        ("Total spent", format_rupees(report["total_spent_paise"])),
        ("Invoices", str(report["invoice_count"])),
    ])
    body.append("")
    if not report["products"]:
        body += ["Nothing bought in this month." if month else "Nothing bought yet.", ""]
        return draw_frame(body, style)
    rows = [
        [product["product_name"], str(product["quantity"]), format_rupees(product["total_paise"])]
        for product in report["products"]
    ]
    body += build_columns(["Product", "Qty", "Amount"], rows, style=style)
    body.append("")
    return draw_frame(body, style)
