from __future__ import annotations

from stm32_mdbook.models import Token


def group_tokens_into_lines(tokens: list[Token]) -> list[list[Token]]:
    if not tokens:
        return []
    lines = []
    current = [tokens[0]]
    for t in tokens[1:]:
        if t.text == "" and t.y_start > 1000:
            if current:
                lines.append(current)
            current = [t]
            continue
        if current and current[-1].text == "":
            lines.append(current)
            current = [t]
            continue
        last_y = current[-1].y_start
        cur_y = t.y_start
        if abs(cur_y - last_y) < 4:
            current.append(t)
        else:
            if current and current[0].text:
                lines.append(current)
            current = [t]
    if current and (current[0].text or len(lines) > 0):
        lines.append(current)
    return lines


def line_text(line: list[Token]) -> str:
    parts = []
    prev_x1 = None
    for t in line:
        if not t.text:
            continue
        x0 = t.x0
        if prev_x1 is not None and x0 - prev_x1 > 2:
            parts.append(" ")
        parts.append(t.text)
        prev_x1 = t.x1
    return "".join(parts)


def line_page(line: list[Token]) -> int:
    for t in line:
        if t.page > 0:
            return t.page
    return 0


def is_page_break(line: list[Token]) -> bool:
    return len(line) == 1 and line[0].text == ""


def line_y_range(line: list[Token]) -> tuple[float, float]:
    y0 = 9999.0
    y1 = 0.0
    for t in line:
        if not t.text:
            continue
        y0 = min(y0, t.bbox[1])
        y1 = max(y1, t.bbox[3])
    return y0, y1


def line_avg_font_size(line: list[Token]) -> float:
    sizes = [t.size for t in line if t.text]
    return sum(sizes) / len(sizes) if sizes else 10.0
