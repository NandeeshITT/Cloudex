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
    name, dates = build_month_heading(report["month"])
    body = build_title(f"REVENUE  {name}", dates)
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

    direct = report["direct"]
    rows = []
    if direct["invoice_count"]:
        money = format_rupees(direct["total_paise"])
        rows.append(["Direct", str(direct["invoice_count"]), money, EMPTY, money])
    rows += [
        [p["partner_name"], str(p["invoice_count"]), format_rupees(p["total_paise"]),
         format_rupees(p["commission_paise"]), format_rupees(p["net_paise"])]
        for p in report["partners"]
    ]
    total = ["Total", str(report["invoice_count"]), format_rupees(report["total_paise"]),
             format_rupees(report["commission_paise"]), format_rupees(report["net_paise"])]
    body += build_columns(["Sold by", "Invoices", "Revenue", "Commission", "Net"], rows, total, style)
    body.append("")
    return draw_frame(body, style)


def build_commission_page(report: dict[str, Any], style: BoxStyle | None = None) -> str:
    name, dates = build_month_heading(report["month"])
    body = build_title(f"COMMISSION  {name}", report["partner_name"], dates)
    body += build_label_lines([
        ("This month", format_rupees(report["month_total_paise"])),
        ("All time", format_rupees(report["all_time_total_paise"])),
    ])
    body.append("")
    if not report["entries"]:
        body += ["No commission in this month.", ""]
        return draw_frame(body, style)
    rows = [
        [e["invoice_number"], format_date(e["issued_at"]), format_rupees(e["invoice_total_paise"]),
         format_percent(e["commission_bps"]), format_rupees(e["amount_paise"])]
        for e in report["entries"]
    ]
    body += build_columns(["Invoice", "Issued", "Invoice total", "Rate", "Commission"], rows, style=style)
    body.append("")
    return draw_frame(body, style)


def build_spend_page(report: dict[str, Any], style: BoxStyle | None = None) -> str:
    month = report.get("month")
    if month:
        name, dates = build_month_heading(month)
        body = build_title(f"YOUR SPENDING  {name}", dates)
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
    rows = [[p["product_name"], str(p["quantity"]), format_rupees(p["total_paise"])] for p in report["products"]]
    body += build_columns(["Product", "Qty", "Amount"], rows, style=style)
    body.append("")
    return draw_frame(body, style)
