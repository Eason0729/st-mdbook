from __future__ import annotations

import gc
import re

from stm32_mdbook.blocks import group_into_blocks, trim_to_section
from stm32_mdbook.markdown import token_to_md
from stm32_mdbook.models import Block, Token, TocEntry
from stm32_mdbook.tables import (
    REGBIT_DESC_RE,
    NOTE_RE,
    TABLE_PATTERN,
    convert_bit_descriptions_to_table,
    fallback_table_to_md,
    find_plumber_table,
    is_access_row,
    is_note_start,
    plumber_table_to_md,
    skip_table_body_lines,
)
from stm32_mdbook.text import is_page_break, line_page, line_text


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


def _note_prefix(text: str) -> str:
    m = NOTE_RE.match(text)
    return m.group(1).capitalize() if m else "Note"


def _prose_line(md_parts: list[str]) -> str:
    result = "".join(md_parts).strip()
    return re.sub(r"\s{2,}", " ", result)


def convert_lines_to_md(
    lines: list[list[Token]],
    toc_entries: list[TocEntry],
    chapter_title: str,
    link_map: dict,
    anchor_map: dict[int, str],
    prefetched_tables: dict[int, list[list[list[str | None]]]] | None = None,
    section_title: str | None = None,
    next_section_title: str | None = None,
) -> str:
    blocks = group_into_blocks(lines, toc_entries, chapter_title)
    trimmed = trim_to_section(blocks, section_title, next_section_title)
    del blocks

    if prefetched_tables is None:
        prefetched_tables = {}

    out: list[str] = []
    out.append(f"# {chapter_title}\n")

    i = 0
    while i < len(trimmed):
        block = trimmed[i]

        if not block.lines:
            i += 1
            continue

        if block.kind == "prose":
            parts = []
            for ln in block.lines:
                md_parts = [token_to_md(t, link_map, anchor_map) for t in ln if t.text.strip()]
                text = _prose_line(md_parts)
                if text:
                    parts.append(text)
            result = " ".join(parts)
            if result:
                out.append("")
                out.append(result)
                out.append("")

        elif block.kind == "heading":
            text = block.text or re.sub(r"\s+", " ", line_text(block.lines[0])).strip()
            out.append("")
            out.append(f"{'#' * block.level} {text}")
            out.append("")

        elif block.kind == "page_break":
            page = line_page(block.lines[0])
            out.append(f"\n<!-- page {page} -->\n")

        elif block.kind == "register_map":
            bit_descs = []
            j = i + 1
            while j < len(trimmed) and trimmed[j].kind == "prose":
                if not trimmed[j].lines:
                    j += 1
                    continue
                lt = line_text(trimmed[j].lines[0]).strip()
                if is_access_row(lt):
                    j += 1
                    continue
                if REGBIT_DESC_RE.match(lt):
                    bit_descs.append(lt)
                    j += 1
                elif lt:
                    break
                else:
                    break
            if bit_descs:
                out.append(convert_bit_descriptions_to_table(bit_descs))
            i = j - 1 if bit_descs else i

        elif block.kind == "note":
            text = re.sub(r"\s+", " ", line_text(block.lines[0])).strip()
            prefix = _note_prefix(text)
            m = NOTE_RE.match(text)
            body = m.group(2).strip() if m else text
            lines_collected = [body]
            j = i + 1
            while j < len(trimmed):
                blk = trimmed[j]
                if blk.kind in ("heading", "table_caption", "note"):
                    break
                if not blk.lines:
                    j += 1
                    continue
                lt = line_text(blk.lines[0]).strip()
                if not lt:
                    break
                lines_collected.append(lt)
                j += 1
            out.append("")
            out.append(f"> **{prefix}:** {' '.join(lines_collected)}")
            out.append("")
            i = j - 1

        elif block.kind == "table_caption":
            text = re.sub(r"\s+", " ", line_text(block.lines[0])).strip()
            m = TABLE_PATTERN.match(text)
            table_num = m.group(2)
            cap = m.group(3)
            page = line_page(block.lines[0])
            plumber_rows, _ = find_plumber_table(page, prefetched_tables, text)
            if plumber_rows:
                out.append(plumber_table_to_md(cap, table_num, plumber_rows))
                j = i + 1
                while j < len(trimmed):
                    lt = line_text(trimmed[j].lines[0]).strip()
                    if not lt:
                        j += 1
                        continue
                    if trimmed[j].kind in ("heading", "note"):
                        break
                    if is_page_break(trimmed[j].lines[0]):
                        break
                    words = [w for w in lt.split() if len(w) > 1]
                    if len(words) >= 6:
                        lo_count = sum(1 for w in words if w and w[0].islower())
                        if lo_count >= 3:
                            break
                    j += 1
                i = j - 1
            else:
                table_block = [block.lines[0]]
                j = i + 1
                while j < len(trimmed):
                    lt = line_text(trimmed[j].lines[0]).strip()
                    if not lt:
                        break
                    j += 1
                tbl_md = fallback_table_to_md(table_block, cap, table_num)
                if tbl_md:
                    out.append(tbl_md)
                else:
                    out.append(text)
                i = j - 1

        elif block.kind == "diagram":
            diagram_lines = [re.sub(r"\s+", " ", line_text(block.lines[0])).strip()]
            j = i + 1
            while j < len(trimmed):
                lt = line_text(trimmed[j].lines[0]).strip()
                if not lt:
                    break
                if _is_diagram_like([trimmed[j].lines[0]]):
                    diagram_lines.append(lt)
                    j += 1
                elif len(lt) < 60:
                    diagram_lines.append(lt)
                    j += 1
                else:
                    break
            if len(diagram_lines) > 4:
                out.append("")
                out.append("```text")
                for dl in diagram_lines:
                    out.append(dl)
                out.append("```")
                out.append("")
            i = j - 1

        elif block.kind == "list":
            text = line_text(block.lines[0]).strip()
            text_norm = re.sub(r"\s+", " ", text)
            if (
                text_norm.startswith("\u2022")
                or text_norm.startswith("\u2013")
                or text_norm.startswith("\u2014")
            ):
                out.append(f"- {text_norm[1:].strip()}")
            else:
                lm = re.match(r"^([a-z])\)\s+(.+)", text_norm)
                if lm:
                    out.append(f"1. {lm.group(2)}")

        i += 1

    del trimmed
    gc.collect()

    result = "\n".join(out)
    result = re.sub(r"\n{4,}", "\n\n\n", result)
    return result
