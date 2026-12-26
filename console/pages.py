"""Building blocks for full-page views (invoice, reports): a fixed-width frame,
label/value blocks and column tables whose first column wraps."""

import textwrap

from console.formatting import BoxStyle, current_style

WIDTH = 64  # characters of content; with margins and frame, 70 in all
GAP = 2  # spaces between columns


def wrap(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width, break_long_words=True) or [""]


def frame(body: list[str], style: BoxStyle | None = None) -> str:
    """Put lines inside a frame with two-space margins."""
    s = style or current_style()
    edge = s.line * (WIDTH + 4)
    return "\n".join(
        [f"{s.top_left}{edge}{s.top_right}",
         *(f"{s.side}  {line.ljust(WIDTH)}  {s.side}" for line in body),
         f"{s.bottom_left}{edge}{s.bottom_right}"]
    )


def rule(style: BoxStyle | None = None) -> str:
    return (style or current_style()).line * WIDTH


def title(*lines: str) -> list[str]:
    return ["", *(line.center(WIDTH).rstrip() for line in lines), ""]


def label_values(pairs: list[tuple[str, str]]) -> list[str]:
    """"Revenue      Rs 1,800.00" lines, values lined up on the right of a column."""
    label_width = max(len(label) for label, _ in pairs) + 4
    value_width = max(len(value) for _, value in pairs)
    return [f"{label.ljust(label_width)}{value.rjust(value_width)}" for label, value in pairs]


def columns(
    headers: list[str],
    rows: list[list[str]],
    footer: list[str] | None = None,
    style: BoxStyle | None = None,
) -> list[str]:
    """A table without borders. Column 0 takes the spare width and wraps; the
    other columns are as wide as their content and line up on the right."""
    every_row = [headers, *rows, *([footer] if footer else [])]
    widths = [max(len(row[i]) for row in every_row) for i in range(len(headers))]
    widths[0] = max(10, WIDTH - sum(widths[1:]) - GAP * (len(headers) - 1))

    def line(cells: list[str]) -> list[str]:
        first = wrap(cells[0], widths[0])
        rest = GAP * " " + (GAP * " ").join(c.rjust(w) for c, w in zip(cells[1:], widths[1:]))
        out = [f"{first[0].ljust(widths[0])}{rest}".rstrip()]
        return out + [more for more in first[1:]]

    lines = [*line(headers), rule(style)]
    for row in rows:
        lines += line(row)
    if footer:
        lines += [rule(style), *line(footer)]
    return lines
