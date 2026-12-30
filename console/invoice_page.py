"""An invoice drawn as one framed page, laid out like a printed invoice."""

from typing import Any

from console.formatting import BoxStyle, detect_box_style, format_rupees, format_time
from console.pages import GAP, WIDTH, draw_frame, wrap_text

SELLER = "Cloudex"  # the admin's company details aren't stored yet (they come with GST)


def build_invoice_page(invoice: dict[str, Any], style: BoxStyle | None = None) -> str:
    s = style or detect_box_style()
    right = [
        ("Invoice", invoice["number"]),
        ("Issued", format_time(invoice["issued_at"])),
        ("Order", invoice["order_number"]),
        ("Status", "Paid"),
    ]
    right_lines = [f"{label:<9}{value}" for label, value in right]
    right_width = max(len(line) for line in right_lines)
    left_width = WIDTH - right_width - GAP

    body: list[str] = ["", "INVOICE".center(WIDTH), ""]
    body += _place_side_by_side([SELLER], right_lines, left_width)
    body.append("")

    billed_to = ["Billed to", *wrap_text(invoice["billing_name"], left_width),
                 *wrap_text(invoice["billing_email"], left_width),
                 *wrap_text(invoice["billing_address"], left_width)]
    sold_through = (
        ["Sold through", *wrap_text(invoice["partner_name"], right_width)] if invoice["partner_name"] else []
    )
    body += _place_side_by_side(billed_to, sold_through, left_width)
    body.append("")
    body += _build_lines_table(invoice, s)
    body.append("")
    return draw_frame(body, s)


def _place_side_by_side(left: list[str], right: list[str], left_width: int) -> list[str]:
    """Two blocks next to each other: left block, a gap, then the right block."""
    height = max(len(left), len(right))
    left = left + [""] * (height - len(left))
    right = right + [""] * (height - len(right))
    return [f"{l.ljust(left_width)}{' ' * GAP}{r}".rstrip() for l, r in zip(left, right)]


def _build_lines_table(invoice: dict[str, Any], s: BoxStyle) -> list[str]:
    qty_w, price_w = 5, 14
    amount_w = max(14, len(format_rupees(invoice["total_paise"])))
    product_w = WIDTH - qty_w - price_w - amount_w - 3 * GAP
    gap = " " * GAP

    def build_row(product: str, qty: str, price: str, amount: str) -> str:
        return f"{product.ljust(product_w)}{gap}{qty.rjust(qty_w)}{gap}{price.rjust(price_w)}{gap}{amount.rjust(amount_w)}"

    lines = [build_row("Product", "Qty", "Price", "Amount"), s.line * WIDTH]
    for item in invoice["items"]:
        names = wrap_text(item["product_name"], product_w)
        lines.append(build_row(names[0], str(item["quantity"]),
                         format_rupees(item["unit_price_paise"]), format_rupees(item["line_total_paise"])))
        lines += [build_row(more, "", "", "") for more in names[1:]]
    lines.append(s.line * WIDTH)
    lines.append(build_row("", "", "Total", format_rupees(invoice["total_paise"])))
    return [line.rstrip() for line in lines]
