from __future__ import annotations

import re

from stm32_mdbook.headings import detect_heading_level
from stm32_mdbook.models import Block, Token, TocEntry
from stm32_mdbook.tables import (
    NOTE_RE,
    TABLE_PATTERN,
    is_note_start,
    is_register_map_row,
    is_table_caption,
)
from stm32_mdbook.text import (
    is_page_break,
    line_avg_font_size,
    line_text,
    line_y_range,
)


def _is_diagram_like(lines_slice: list[list[Token]]) -> bool:
    if len(lines_slice) < 5:
        return False
    short_count = 0
    total = 0
    for ln in lines_slice:
        text = line_text(ln).strip()
        if not text:
            continue
        total += 1
        is_short = len(text) < 55
        is_upperish = text.upper() == text or re.search(r"[|+\-~=]{3,}", text)
        is_diagram_symbol = re.match(r"^[A-Z\d_\s\-+|=~<>\\/]+$", text)
        if is_short and (is_upperish or is_diagram_symbol):
            short_count += 1
    return total >= 6 and short_count >= total * 0.6


def _line_kind(
    line: list[Token],
    known_titles: dict[str, int],
    numbered: dict[str, int],
    chapter_title_lower: str,
    parent_chapter_titles: set[str],
) -> tuple[str, int]:
    text = line_text(line).strip()
    if not text:
        return "blank", 0

    if is_page_break(line):
        return "page_break", 0

    text_norm = re.sub(r"\s+", " ", text).strip()
    text_lower = text_norm.lower()

    num_match = re.match(r"^(\d+(?:\.\d+)+)\s+(.+)$", text_norm)
    toc_level = None
    if num_match:
        num = num_match.group(1)
        if num in numbered:
            toc_level = numbered[num]

    if toc_level is None:
        if text_lower in known_titles:
            toc_level = known_titles[text_lower]

    if toc_level:
        if not (toc_level == 2 and text_lower == chapter_title_lower):
            if text_lower not in parent_chapter_titles:
                return "heading", toc_level

    fh = detect_heading_level(line)
    if fh:
        if not (fh == 2 and text_lower == chapter_title_lower):
            if text_lower not in parent_chapter_titles:
                return "heading", fh

    if is_register_map_row(text_norm):
        return "register_map", 0

    if is_table_caption(text_norm):
        return "table_caption", 0

    if is_note_start(text_norm):
        return "note", 0

    if _is_diagram_like([line]):
        return "diagram", 0

    if (
        text_norm.startswith("\u2022")
        or text_norm.startswith("\u2013")
        or text_norm.startswith("\u2014")
    ):
        return "list", 0

    if re.match(r"^([a-z])\)\s+(.+)", text_norm):
        return "list", 0

    return "prose", 0


def group_into_blocks(
    lines: list[list[Token]],
    toc_entries: list[TocEntry],
    chapter_title: str,
) -> list[Block]:
    chapter_title_lower = chapter_title.lower().strip()

    known_titles: dict[str, int] = {}
    for entry in toc_entries:
        for child in entry.children:
            known_titles[child.title.lower().strip()] = child.level + 1
            for grandchild in child.children:
                known_titles[grandchild.title.lower().strip()] = grandchild.level + 1

    numbered: dict[str, int] = {}
    for entry in toc_entries:
        for child in entry.children:
            m = re.match(r"^(\d+(?:\.\d+)*)\s", child.title)
            if m:
                numbered[m.group(1)] = child.level + 1

    parent_chapter_titles: set[str] = set()
    for entry in toc_entries:
        if entry.parent and entry.level == 2:
            parent_chapter_titles.add(entry.parent.title.lower().strip())

    blocks: list[Block] = []
    prose_buffer: list[list[Token]] = []

    def flush_prose():
        if not prose_buffer:
            return

        def has_text(l):
            return any(t.text.strip() for t in l)

        prose_lines = [l for l in prose_buffer if has_text(l)]
        if not prose_lines:
            prose_buffer.clear()
            return

        if len(prose_lines) == 1:
            blocks.append(Block(kind="prose", lines=prose_lines))
            prose_buffer.clear()
            return

        para: list[list[Token]] = [prose_lines[0]]
        for i in range(1, len(prose_lines)):
            prev_line = prose_lines[i - 1]
            curr_line = prose_lines[i]

            _, prev_y1 = line_y_range(prev_line)
            curr_y0, _ = line_y_range(curr_line)
            gap = curr_y0 - prev_y1

            line_height = line_avg_font_size(prev_line) * 1.2

            if gap < line_height * 1.5:
                para.append(curr_line)
            else:
                blocks.append(Block(kind="prose", lines=para))
                para = [curr_line]

        blocks.append(Block(kind="prose", lines=para))
        prose_buffer.clear()

    for line in lines:
        kind, level = _line_kind(
            line, known_titles, numbered, chapter_title_lower, parent_chapter_titles
        )

        if kind == "prose":
            prose_buffer.append(line)
            continue

        flush_prose()

        if kind == "blank":
            continue

        if kind == "heading":
            text_val = re.sub(r"\s+", " ", line_text(line)).strip()
            blocks.append(Block(kind="heading", lines=[line], level=level, text=text_val))
        else:
            blocks.append(Block(kind=kind, lines=[line]))


    flush_prose()

    return blocks


def trim_to_section(
    blocks: list[Block],
    section_title: str | None,
    next_section_title: str | None,
) -> list[Block]:
    if not blocks:
        return blocks

    start_idx = 0
    if section_title:
        sec_lower = section_title.lower().strip()
        found = False
        for i, b in enumerate(blocks):
            if b.kind == "heading":
                text = line_text(b.lines[0]).strip().lower()
                if text == sec_lower:
                    start_idx = i + 1
                    found = True
                    break
        if not found:
            sec_num = section_title.strip().split()[0]
            for i, b in enumerate(blocks):
                if b.kind == "heading":
                    text = line_text(b.lines[0]).strip()
                    if text.startswith(sec_num):
                        start_idx = i + 1
                        break

    end_idx = len(blocks)
    if next_section_title:
        next_lower = next_section_title.lower().strip()
        next_num = next_section_title.strip().split()[0]
        for i in range(start_idx, len(blocks)):
            b = blocks[i]
            if b.kind == "heading":
                text = line_text(b.lines[0]).strip().lower()
                if text == next_lower or text.startswith(next_num):
                    if text.startswith(next_num):
                        end_idx = i
                        break

    return blocks[start_idx:end_idx]
