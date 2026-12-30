"""An invoice drawn as one framed page, laid out like a printed invoice."""

from typing import Any

from console.formatting import BoxStyle, detect_box_style, format_rupees, format_time
from console.pages import COLUMN_GAP, CONTENT_WIDTH, draw_frame, wrap_text

SELLER = "Cloudex"  # the admin's company details aren't stored yet (they come with GST)


def build_invoice_page(invoice: dict[str, Any], style: BoxStyle | None = None) -> str:
    box_style = style or detect_box_style()
    invoice_details = [
        ("Invoice", invoice["number"]),
        ("Issued", format_time(invoice["issued_at"])),
        ("Order", invoice["order_number"]),
        ("Status", "Paid"),
    ]
    detail_lines = [f"{label:<9}{value}" for label, value in invoice_details]
    right_width = max(len(line) for line in detail_lines)
    left_width = CONTENT_WIDTH - right_width - COLUMN_GAP

    body: list[str] = ["", "INVOICE".center(CONTENT_WIDTH), ""]
    body += _place_side_by_side([SELLER], detail_lines, left_width)
    body.append("")

    billed_to = ["Billed to", *wrap_text(invoice["billing_name"], left_width),
                 *wrap_text(invoice["billing_email"], left_width),
                 *wrap_text(invoice["billing_address"], left_width)]
    sold_through = (
        ["Sold through", *wrap_text(invoice["partner_name"], right_width)] if invoice["partner_name"] else []
    )
    body += _place_side_by_side(billed_to, sold_through, left_width)
    body.append("")
    body += _build_lines_table(invoice, box_style)
    body.append("")
    return draw_frame(body, box_style)


def _place_side_by_side(left: list[str], right: list[str], left_width: int) -> list[str]:
    """Two blocks next to each other: left block, a gap, then the right block."""
    height = max(len(left), len(right))
    left = left + [""] * (height - len(left))
    right = right + [""] * (height - len(right))
    return [
        f"{left_line.ljust(left_width)}{' ' * COLUMN_GAP}{right_line}".rstrip()
        for left_line, right_line in zip(left, right)
    ]


def _build_lines_table(invoice: dict[str, Any], box_style: BoxStyle) -> list[str]:
    quantity_width, price_width = 5, 14
    amount_width = max(14, len(format_rupees(invoice["total_paise"])))
    product_width = CONTENT_WIDTH - quantity_width - price_width - amount_width - 3 * COLUMN_GAP
    gap = " " * COLUMN_GAP

    def build_row(product: str, quantity: str, price: str, amount: str) -> str:
        return (
            f"{product.ljust(product_width)}{gap}{quantity.rjust(quantity_width)}{gap}"
            f"{price.rjust(price_width)}{gap}{amount.rjust(amount_width)}"
        )

    lines = [build_row("Product", "Qty", "Price", "Amount"), box_style.line * CONTENT_WIDTH]
    for item in invoice["items"]:
        name_lines = wrap_text(item["product_name"], product_width)
        lines.append(build_row(name_lines[0], str(item["quantity"]),
                         format_rupees(item["unit_price_paise"]), format_rupees(item["line_total_paise"])))
        lines += [build_row(extra_line, "", "", "") for extra_line in name_lines[1:]]
    lines.append(box_style.line * CONTENT_WIDTH)
    lines.append(build_row("", "", "Total", format_rupees(invoice["total_paise"])))
    return [line.rstrip() for line in lines]
