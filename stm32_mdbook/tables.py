from __future__ import annotations

import functools
import re
from typing import Optional

import pdfplumber

from stm32_mdbook.config import PDF_PATH
from stm32_mdbook.headings import detect_heading_level
from stm32_mdbook.models import Token
from stm32_mdbook.text import is_page_break, line_text

REGBIT_FULL_HEADER_RE = re.compile(
    r"31\s+30\s+29\s+28\s+27\s+26\s+25\s+24\s+23\s+22\s+21\s+20"
    r"\s+19\s+18\s+17\s+16\s+15\s+14\s+13\s+12\s+11\s+10\s+9\s+8\s+7\s+6\s+5\s+4\s+3\s+2\s+1\s+0"
)
REGBIT_HALF_HEADER_RE = re.compile(
    r"15\s+14\s+13\s+12\s+11\s+10\s+9\s+8\s+7\s+6\s+5\s+4\s+3\s+2\s+1\s+0"
)
REGBIT_ACCESS_RE = re.compile(r"^[rws\d\s]+$")
REGBIT_DESC_RE = re.compile(r"^(Bit)s?\s+(\d+(?:[:]\d+)?)\s*(.+)?", re.IGNORECASE)
REGBIT_SINGLE_RE = re.compile(r"^(Bit)\s+(\d+)\s*([^:]+?):?\s*(.*)")

TABLE_PATTERN = re.compile(r"^(Table)\s+(\d+)[.:]\s*(.+)", re.IGNORECASE)
REGISTER_MAP_RE = re.compile(r"register\s*map", re.IGNORECASE)
NOTE_RE = re.compile(r"^(Note|Caution|Warning)[:\s]+(.+)", re.IGNORECASE)


def is_register_map_row(text: str) -> bool:
    t = text.replace(" ", "")
    return (
        REGBIT_FULL_HEADER_RE.search(t) is not None
        or REGBIT_HALF_HEADER_RE.search(t) is not None
    )


def is_access_row(text: str) -> bool:
    t = text.strip()
    return bool(t) and REGBIT_ACCESS_RE.match(t) and len(t) > 20


def convert_bit_descriptions_to_table(bit_lines: list[str]) -> str:
    rows = []
    for bl in bit_lines:
        m = REGBIT_SINGLE_RE.match(bl)
        if m:
            bit_num = m.group(2)
            bit_name = m.group(3).strip()
            desc = m.group(4).strip()
            rows.append((bit_num, bit_name, desc))
            continue
        m2 = REGBIT_DESC_RE.match(bl)
        if m2:
            bit_range = m2.group(2)
            desc = m2.group(3).strip()
            rows.append((bit_range, "", desc))
            continue
    if not rows:
        return ""

    lines = []
    lines.append("")
    lines.append("| Bits | Name | Description |")
    lines.append("|------|------|-------------|")
    for bits, name, desc in rows:
        desc = desc.replace("|", "\\|")
        lines.append(f"| {bits} | {name} | {desc} |")
    lines.append("")
    return "\n".join(lines)


def is_table_caption(text: str) -> bool:
    return TABLE_PATTERN.match(text) is not None


def is_register_map_caption(text: str) -> bool:
    return bool(REGISTER_MAP_RE.search(text))


def is_note_start(text: str) -> Optional[str]:
    m = NOTE_RE.match(text)
    return m.group(1).capitalize() if m else None


def prefetch_tables(
    start_page: int, end_page: int
) -> dict[int, list[list[list[str | None]]]]:
    pd = _get_pdfplumber()
    result: dict[int, list[list[list[str | None]]]] = {}
    for pn in range(start_page - 1, end_page):
        if pn >= len(pd.pages):
            break
        page = pd.pages[pn]
        tables = page.extract_tables()
        if tables:
            cleaned = []
            for tbl in tables:
                ct = _clean_plumber_table(tbl)
                if ct and len(ct) >= 2:
                    cleaned.append(ct)
            if cleaned:
                result[pn + 1] = cleaned
    return result


@functools.lru_cache(maxsize=1)
def _get_pdfplumber():
    return pdfplumber.open(PDF_PATH)


def _clean_plumber_table(tbl: list[list[str | None]]) -> list[list[str | None]]:
    if not tbl:
        return []
    rows = [r for r in tbl if r and any(c is not None and str(c).strip() for c in r)]
    if not rows:
        return []
    col_count = max(
        max(i for i, c in enumerate(r) if c is not None and str(c).strip()) + 1
        if r
        else 0
        for r in rows
    )
    rows = [r[:col_count] for r in rows]
    first_non_none = min(
        (
            next(
                (i for i, c in enumerate(r) if c is not None and str(c).strip()),
                col_count,
            )
            for r in rows
            if r
        ),
        default=0,
    )
    if first_non_none > 0:
        rows = [r[first_non_none:] for r in rows]
    return rows


def plumber_table_to_md(
    caption: str, table_num: str, plumber_rows: list[list[str | None]]
) -> str:
    if not plumber_rows or len(plumber_rows) < 1:
        return f"\n**Table {table_num}.** {caption}\n\n"

    out = [f"\n**Table {table_num}.** {caption}\n"]

    ncols = max(len(r) for r in plumber_rows)

    data_start = 0
    if ncols > 0 and len(plumber_rows[0]) < ncols:
        out.append("")
        out.append(
            "| " + " | ".join(_cell_text(c) or "" for c in plumber_rows[0]) + " |"
        )
        out.append(
            "|" + "|".join([" --- " for _ in range(len(plumber_rows[0]))]) + "|"
        )
        data_start = 1
    else:
        out.append("")
        out.append(
            "| " + " | ".join(_cell_text(c) or "" for c in plumber_rows[0]) + " |"
        )
        out.append("|" + "|".join([" --- " for _ in range(ncols)]) + "|")
        data_start = 1

    for row in plumber_rows[data_start:]:
        cells = [_cell_text(c) or "" for c in row]
        while len(cells) < ncols:
            cells.append("")
        out.append("| " + " | ".join(cells) + " |")

    out.append("")
    return "\n".join(out)


def _cell_text(val: str | None) -> str | None:
    if val is None:
        return ""
    s = str(val).strip()
    return s.replace("\n", " ").replace("|", "\\|") if s else ""


def find_plumber_table(
    page: int,
    prefetched: dict[int, list[list[list[str | None]]]],
    caption: str,
) -> tuple[list[list[str | None]] | None, int]:
    tables = prefetched.get(page, [])
    if not tables:
        return None, 0

    if is_register_map_caption(caption):
        return None, 0

    m = TABLE_PATTERN.match(caption)
    if m:
        table_num = int(m.group(2))
        idx = min(table_num % 10 - 1, len(tables) - 1)
        if idx >= 0:
            return tables[idx], idx

    if len(tables) == 1:
        return tables[0], 0

    return None, 0


def skip_table_body_lines(
    lines: list[list[Token]], start: int, page: int
) -> int:
    i = start
    while i < len(lines):
        lt = line_text(lines[i]).strip()
        if not lt:
            i += 1
            continue
        if detect_heading_level(lines[i]):
            break
        if is_note_start(lt):
            break
        if is_page_break(lines[i]):
            break
        words = [w for w in lt.split() if len(w) > 1]
        if len(words) >= 6:
            lo_count = sum(1 for w in words if w and w[0].islower())
            if lo_count >= 3:
                break
        i += 1
    return i


def fallback_table_to_md(
    table_block: list[list[Token]], cap: str, table_num: str
) -> str | None:
    if not table_block:
        return None
    lines_out = [f"\n**Table {table_num}.** {cap}\n"]
    lines_out.append("")
    lines_out.append("```text")
    for lb in table_block:
        lt = line_text(lb).strip()
        if lt:
            lines_out.append(lt)
    lines_out.append("```")
    lines_out.append("")
    return "\n".join(lines_out)
