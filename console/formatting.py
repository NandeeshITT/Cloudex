"""Money in rupees, and boxes and tables for the console."""

import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


def format_rupees(paise: int) -> str:
    """499900 -> "Rs 4,999.00", grouped the Indian way (1,00,000)."""
    rupees, paise_part = divmod(abs(paise), 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join([head, *pairs, tail])
    sign = "-" if paise < 0 else ""
    return f"{sign}Rs {digits}.{paise_part:02d}"


def parse_rupees(text: str) -> int:
    """"4999.50" -> 499950. At most two decimal places."""
    try:
        amount = Decimal(text.strip().replace(",", ""))
    except InvalidOperation:
        raise ValueError("Enter an amount like 4999 or 4999.50") from None
    if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
        raise ValueError("Use at most two decimal places")
    return int(amount * 100)


# --- Boxes and tables ---


@dataclass(frozen=True)
class BoxStyle:
    line: str
    side: str
    top_left: str
    top_right: str
    bottom_left: str
    bottom_right: str
    top_join: str
    bottom_join: str
    left_join: str
    right_join: str
    cross: str


UNICODE = BoxStyle("─", "│", "┌", "┐", "└", "┘", "┬", "┴", "├", "┤", "┼")
ASCII = BoxStyle("-", "|", "+", "+", "+", "+", "+", "+", "+", "+", "+")


def current_style() -> BoxStyle:
    """Box-drawing characters if the terminal can show them, plain ASCII otherwise."""
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "─│┌┐└┘┬┴├┤┼".encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return ASCII
    return UNICODE


def box(title: str, lines: list[str], style: BoxStyle | None = None) -> str:
    """A framed block with the title in the top border."""
    s = style or current_style()
    # Room for "─ title ─" so the title never touches the corner.
    inner = max([len(title) + 4, *(len(line) + 2 for line in lines)])
    top = f"{s.line} {title} ".ljust(inner, s.line)
    body = [f"{s.side} {line.ljust(inner - 2)} {s.side}" for line in lines]
    return "\n".join(
        [f"{s.top_left}{top}{s.top_right}", *body, f"{s.bottom_left}{s.line * inner}{s.bottom_right}"]
    )


def table(
    headers: list[str],
    rows: list[list[str]],
    right_align: frozenset[int] = frozenset(),
    style: BoxStyle | None = None,
) -> str:
    """A table with borders. Columns in right_align (by index) line up on the right."""
    s = style or current_style()
    widths = [max(len(str(cell)) for cell in column) for column in zip(headers, *rows)]

    def border(left: str, join: str, right: str) -> str:
        return left + join.join(s.line * (width + 2) for width in widths) + right

    def row(cells: list[str]) -> str:
        parts = [
            str(cell).rjust(width) if index in right_align else str(cell).ljust(width)
            for index, (cell, width) in enumerate(zip(cells, widths))
        ]
        return s.side + s.side.join(f" {part} " for part in parts) + s.side

    return "\n".join(
        [
            border(s.top_left, s.top_join, s.top_right),
            row(headers),
            border(s.left_join, s.cross, s.right_join),
            *(row(cells) for cells in rows),
            border(s.bottom_left, s.bottom_join, s.bottom_right),
        ]
    )
