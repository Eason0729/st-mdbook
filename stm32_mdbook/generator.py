from __future__ import annotations

import gc
import re

import pymupdf

from stm32_mdbook.config import OUTPUT_DIR, SRC_DIR
from stm32_mdbook.markdown import make_anchor_id
from stm32_mdbook.models import TocEntry, _chapter_number
from stm32_mdbook.converter import convert_lines_to_md
from stm32_mdbook.tokens import extract_tokens
from stm32_mdbook.text import group_tokens_into_lines
from stm32_mdbook.tables import prefetch_tables


def generate_mdbook(
    chapters: list[TocEntry],
    doc: pymupdf.Document,
    anchor_map: dict[int, str],
    link_map: dict,
):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SRC_DIR.mkdir(parents=True, exist_ok=True)

    total_sections = 0

    for ch in chapters:
        num = _chapter_number(ch.title)
        ch_dir_name = f"ch{num:02d}_{make_anchor_id(ch.title)}"
        ch_dir = SRC_DIR / ch_dir_name
        ch_dir.mkdir(parents=True, exist_ok=True)
        ch.filename = f"{ch_dir_name}/index.md"

        sections = [sec for sec in ch.children if sec.level == 2]

        if not sections:
            tokens = extract_tokens(doc, ch.page, ch.page_end)
            lines = group_tokens_into_lines(tokens)
            del tokens
            prefetched = prefetch_tables(ch.page, ch.page_end)
            md_text = convert_lines_to_md(
                lines,
                list(ch.children),
                ch.title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
            )
            del lines, prefetched
            gc.collect()
        elif len(sections) == 1:
            tokens = extract_tokens(doc, sections[0].page, sections[0].page_end)
            lines = group_tokens_into_lines(tokens)
            del tokens
            prefetched = prefetch_tables(sections[0].page, sections[0].page_end)
            md_text = convert_lines_to_md(
                lines,
                [sections[0]] + sections[0].children,
                sections[0].title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
                section_title=sections[0].title,
            )
            del lines, prefetched
            gc.collect()
        else:
            intro_lines = [f"# {ch.title}"]
            intro_lines.append("")
            for sec in sections:
                intro_lines.append(f"- [{sec.title}](./{_section_filename(sec)})")
            intro_lines.append("")
            md_text = "\n".join(intro_lines)

        index_path = ch_dir / "index.md"
        index_path.write_text(md_text, encoding="utf-8")
        del md_text
        print(f"    {ch.filename}")

        for idx, sec in enumerate(sections):
            sec_filename = _section_filename(sec)
            sec_relpath = f"{ch_dir_name}/{sec_filename}"

            all_in_section = [sec] + sec.children

            next_sec_title = sections[idx + 1].title if idx + 1 < len(sections) else None

            start_page = sec.page
            end_page = sec.page_end

            tokens = extract_tokens(doc, start_page, end_page)
            lines = group_tokens_into_lines(tokens)
            del tokens

            prefetched = prefetch_tables(start_page, end_page)

            md_text = convert_lines_to_md(
                lines,
                all_in_section,
                sec.title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
                section_title=sec.title,
                next_section_title=next_sec_title,
            )
            del lines, prefetched
            gc.collect()

            filepath = SRC_DIR / sec_relpath
            filepath.write_text(md_text, encoding="utf-8")
            del md_text
            total_sections += 1
            print(f"    {sec_relpath} ({filepath.stat().st_size:,} bytes)")

        del sections

    summary = ["# Summary", ""]
    for ch in chapters:
        num = _chapter_number(ch.title)
        ch_dir_name = f"ch{num:02d}_{make_anchor_id(ch.title)}"
        sections = [sec for sec in ch.children if sec.level == 2]

        summary.append(f"- [{ch.title}](./{ch_dir_name}/index.md)")
        for sec in sections:
            summary.append(
                f"  - [{_sidebar_label(sec.title)}](./{ch_dir_name}/{_section_filename(sec)})"
            )
        summary.append("")

    (SRC_DIR / "SUMMARY.md").write_text("\n".join(summary), encoding="utf-8")

    (OUTPUT_DIR / "book.toml").write_text(
        """[book]
title = "STM32F4 Reference Manual"
authors = ["STMicroelectronics"]
description = "RM0090: STM32F405/415, STM32F407/417, STM32F427/437 and STM32F429/439 Reference Manual"
language = "en"

[build]
build-dir = "book"
create-missing = false

[output.html]
mathjax-support = true

[output.html.search]
limit-results = 30
""",
        encoding="utf-8",
    )

    (OUTPUT_DIR / ".gitignore").write_text("book/\n", encoding="utf-8")

    print(f"\nGenerated {total_sections} section files in {SRC_DIR}")


def _section_filename(sec: TocEntry) -> str:
    num = sec.title.strip().split()[0]
    num_clean = re.sub(r"[^\w\-\.]", "", num)
    base = make_anchor_id(sec.title)
    return f"{num_clean}_{base}.md"


def _sidebar_label(title: str) -> str:
    return re.sub(r"^\d+(?:\.\d+)*\s+", "", title).strip()
