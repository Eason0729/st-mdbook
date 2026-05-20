from __future__ import annotations

import gc

import pymupdf

from stm32_mdbook.config import PDF_PATH
from stm32_mdbook.markdown import build_anchor_map, extract_link_map
from stm32_mdbook.toc import parse_toc
from stm32_mdbook.generator import generate_mdbook


def main():
    print("Opening PDF...")
    doc = pymupdf.open(PDF_PATH)
    print(f"  {len(doc)} pages")

    print("Parsing TOC bookmarks...")
    chapters = parse_toc(doc)
    l2_total = sum(len(ch.children) for ch in chapters)
    print(f"  {len(chapters)} chapters, {l2_total} sections")

    print("Building anchor map...")
    anchor_map = build_anchor_map(chapters)
    print(f"  {len(anchor_map)} page anchors")

    print("Extracting link annotations...")
    link_map = extract_link_map(doc)
    print(f"  {len(link_map)} link annotations")

    print("Generating mdbook structure...")
    generate_mdbook(chapters, doc, anchor_map, link_map)

    doc.close()
    del doc, chapters, anchor_map, link_map
    gc.collect()

    print("\nDone! Run: cd mdbook && mdbook build")


if __name__ == "__main__":
    main()
