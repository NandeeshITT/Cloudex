"""Money in rupees, and boxes and tables for the console."""

import sys
import textwrap
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

# The business time zone. The server stores UTC; people read Indian time.
BUSINESS_TIMEZONE = ZoneInfo("Asia/Kolkata")


def format_time(iso_text: str) -> str:
    """"2026-12-26T08:35:00Z" -> "26 Dec 2026, 14:05" (Indian time)."""
    return _convert_to_local_time(iso_text).strftime("%d %b %Y, %H:%M")


def format_date(iso_text: str) -> str:
    """"2026-12-26T08:35:00Z" -> "26 Dec 2026" (Indian time)."""
    return _convert_to_local_time(iso_text).strftime("%d %b %Y")


def _convert_to_local_time(iso_text: str) -> datetime:
    return datetime.fromisoformat(iso_text.replace("Z", "+00:00")).astimezone(BUSINESS_TIMEZONE)


def get_current_month() -> str:
    """This month in Indian time, e.g. "2026-12"."""
    return datetime.now(BUSINESS_TIMEZONE).strftime("%Y-%m")


def build_month_heading(month: str) -> tuple[str, str]:
    """"2026-12" -> ("DECEMBER 2026", "1 Dec 2026 to 31 Dec 2026, Indian time")."""
    year, month_number = int(month[:4]), int(month[5:])
    first_day = datetime(year, month_number, 1)
    next_month_start = datetime(year + 1, 1, 1) if month_number == 12 else datetime(year, month_number + 1, 1)
    last_day = (next_month_start - first_day).days
    return (
        first_day.strftime("%B %Y").upper(),
        f"1 {first_day:%b %Y} to {last_day} {first_day:%b %Y}, Indian time",
    )


def format_rupees(paise: int) -> str:
    """499900 -> "Rs 4,999.00", grouped the Indian way (1,00,000)."""
    rupees, paise_part = divmod(abs(paise), 100)
    digits = str(rupees)
    if len(digits) > 3:
        leading_digits, last_three_digits = digits[:-3], digits[-3:]
        digit_pairs = []
        while len(leading_digits) > 2:
            digit_pairs.insert(0, leading_digits[-2:])
            leading_digits = leading_digits[:-2]
        digits = ",".join([leading_digits, *digit_pairs, last_three_digits])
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


def format_percent(basis_points: int) -> str:
    """725 basis points -> "7.25%"."""
    return f"{basis_points / 100:.2f}%"


def parse_percent(text: str) -> int:
    """"7.25" -> 725 basis points. 0 to 100, at most two decimal places."""
    cleaned = text.strip().removesuffix("%").strip()
    try:
        percent = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError("Enter a percentage like 10 or 7.25") from None
    if not percent.is_finite() or percent != percent.quantize(Decimal("0.01")):
        raise ValueError("Use at most two decimal places")
    if not 0 <= percent <= 100:
        raise ValueError("Commission must be between 0 and 100%")
    return int(percent * 100)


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


def detect_box_style() -> BoxStyle:
    """Box-drawing characters if the terminal can show them, plain ASCII otherwise."""
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "─│┌┐└┘┬┴├┤┼".encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return ASCII
    return UNICODE


def draw_box(title: str, lines: list[str], style: BoxStyle | None = None) -> str:
    """A framed block with the title in the top border."""
    box_style = style or detect_box_style()
    # Room for "─ title ─" so the title never touches the corner.
    inner_width = max([len(title) + 4, *(len(line) + 2 for line in lines)])
    top_border = f"{box_style.line} {title} ".ljust(inner_width, box_style.line)
    body = [f"{box_style.side} {line.ljust(inner_width - 2)} {box_style.side}" for line in lines]
    return "\n".join(
        [
            f"{box_style.top_left}{top_border}{box_style.top_right}",
            *body,
            f"{box_style.bottom_left}{box_style.line * inner_width}{box_style.bottom_right}",
        ]
    )


EMPTY = "-"  # shown, centered, when a cell has no value


def draw_table(
    headers: list[str],
    rows: list[list[str]],
    right_align: frozenset[int] = frozenset(),
    max_width: dict[int, int] | None = None,
    style: BoxStyle | None = None,
) -> str:
    """A table with borders.

    right_align: column numbers that line up on the right (numbers, money).
    max_width: column number -> width; longer text wraps onto extra lines in the cell.
    A cell holding only "-" (no value) is centered.
    """
    box_style = style or detect_box_style()
    width_limits = max_width or {}

    def wrap_cell(column_index: int, cell: str) -> list[str]:
        limit = width_limits.get(column_index)
        if limit is None or len(cell) <= limit:
            return [cell]
        return textwrap.wrap(cell, limit, break_long_words=True) or [""]

    wrapped_rows = [[wrap_cell(column_index, str(cell)) for column_index, cell in enumerate(row)] for row in rows]
    widths = [
        max([len(header), *(len(line) for row in wrapped_rows for line in row[column_index])])
        for column_index, header in enumerate(headers)
    ]

    def draw_border(left: str, join: str, right: str) -> str:
        return left + join.join(box_style.line * (width + 2) for width in widths) + right

    def draw_line(cells: list[str]) -> str:
        parts = []
        for column_index, (cell, width) in enumerate(zip(cells, widths)):
            if cell == EMPTY:
                parts.append(cell.center(width))
            elif column_index in right_align:
                parts.append(cell.rjust(width))
            else:
                parts.append(cell.ljust(width))
        return box_style.side + box_style.side.join(f" {part} " for part in parts) + box_style.side

    def draw_row(cells: list[list[str]]) -> list[str]:
        """One table row; as tall as its longest wrapped cell."""
        height = max(len(lines) for lines in cells)
        return [
            draw_line([lines[line_index] if line_index < len(lines) else "" for lines in cells])
            for line_index in range(height)
        ]

    return "\n".join(
        [
            draw_border(box_style.top_left, box_style.top_join, box_style.top_right),
            draw_line(headers),
            draw_border(box_style.left_join, box_style.cross, box_style.right_join),
            *(text for cells in wrapped_rows for text in draw_row(cells)),
            draw_border(box_style.bottom_left, box_style.bottom_join, box_style.bottom_right),
        ]
    )
