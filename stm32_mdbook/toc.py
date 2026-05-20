from __future__ import annotations

import pymupdf

from stm32_mdbook.config import FIRST_CONTENT_PAGE
from stm32_mdbook.models import TocEntry


def parse_toc(doc: pymupdf.Document) -> list[TocEntry]:
    raw = doc.get_toc()
    root = TocEntry(level=0, title="root", page=0)
    stack = [root]
    for level, title, page in raw:
        title = title.strip()
        while level <= stack[-1].level:
            stack.pop()
        parent = stack[-1]
        entry = TocEntry(level=level, title=title, page=page, parent=parent)
        parent.children.append(entry)
        stack.append(entry)
    chapters = []
    for ch in root.children:
        if ch.level == 1 and ch.page >= FIRST_CONTENT_PAGE:
            chapters.append(ch)
    _compute_page_ranges(root, len(doc))
    return chapters


def _compute_page_ranges(root: TocEntry, total_pages: int) -> int:
    def _assign_ends(node: TocEntry, default_end: int):
        children = node.children
        for i, child in enumerate(children):
            if i < len(children) - 1:
                child.page_end = children[i + 1].page
            else:
                child.page_end = default_end
            if child.children:
                _assign_ends(child, child.page_end)
        if children:
            node.page_end = children[-1].page_end

    _assign_ends(root, total_pages)

    def _ensure_min_page(node: TocEntry):
        if node.page_end < node.page:
            node.page_end = node.page + 1
        for child in node.children:
            _ensure_min_page(child)

    _ensure_min_page(root)
    return total_pages
