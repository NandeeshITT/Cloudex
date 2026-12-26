"""An invoice drawn as one framed page, laid out like a printed invoice."""

import textwrap
from typing import Any

from console.formatting import BoxStyle, current_style, format_rupees, format_time

WIDTH = 64  # characters of content; with margins and frame, 70 in all
GAP = 2  # spaces between columns
SELLER = "Cloudex"  # the admin's company details aren't stored yet (they come with GST)


def invoice_page(invoice: dict[str, Any], style: BoxStyle | None = None) -> str:
    s = style or current_style()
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
    body += _side_by_side([SELLER], right_lines, left_width)
    body.append("")

    billed_to = ["Billed to", *_wrap(invoice["billing_name"], left_width),
                 *_wrap(invoice["billing_email"], left_width),
                 *_wrap(invoice["billing_address"], left_width)]
    sold_through = (
        ["Sold through", *_wrap(invoice["partner_name"], right_width)] if invoice["partner_name"] else []
    )
    body += _side_by_side(billed_to, sold_through, left_width)
    body.append("")
    body += _lines_table(invoice, s)
    body.append("")

    frame = s.line * (WIDTH + 4)
    return "\n".join(
        [f"{s.top_left}{frame}{s.top_right}",
         *(f"{s.side}  {line.ljust(WIDTH)}  {s.side}" for line in body),  # two-space margins
         f"{s.bottom_left}{frame}{s.bottom_right}"]
    )


def _wrap(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width, break_long_words=True) or [""]


def _side_by_side(left: list[str], right: list[str], left_width: int) -> list[str]:
    """Two blocks next to each other: left block, a gap, then the right block."""
    height = max(len(left), len(right))
    left = left + [""] * (height - len(left))
    right = right + [""] * (height - len(right))
    return [f"{l.ljust(left_width)}{' ' * GAP}{r}".rstrip() for l, r in zip(left, right)]


def _lines_table(invoice: dict[str, Any], s: BoxStyle) -> list[str]:
    qty_w, price_w = 5, 14
    amount_w = max(14, len(format_rupees(invoice["total_paise"])))
    product_w = WIDTH - qty_w - price_w - amount_w - 3 * GAP
    gap = " " * GAP

    def row(product: str, qty: str, price: str, amount: str) -> str:
        return f"{product.ljust(product_w)}{gap}{qty.rjust(qty_w)}{gap}{price.rjust(price_w)}{gap}{amount.rjust(amount_w)}"

    lines = [row("Product", "Qty", "Price", "Amount"), s.line * WIDTH]
    for item in invoice["items"]:
        names = _wrap(item["product_name"], product_w)
        lines.append(row(names[0], str(item["quantity"]),
                         format_rupees(item["unit_price_paise"]), format_rupees(item["line_total_paise"])))
        lines += [row(more, "", "", "") for more in names[1:]]
    lines.append(s.line * WIDTH)
    lines.append(row("", "", "Total", format_rupees(invoice["total_paise"])))
    return [line.rstrip() for line in lines]
