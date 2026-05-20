from __future__ import annotations

import re

import pymupdf

from stm32_mdbook.models import TocEntry, Token


def make_anchor_id(title: str) -> str:
    text = title.strip()
    text = re.sub(r"[^\w\s\-]", "", text)
    text = re.sub(r"\s+", "-", text)
    text = text.lower().strip("-")
    text = text.replace(".", "")
    return text


def build_anchor_map(chapters: list[TocEntry]) -> dict[int, str]:
    anchors: dict[int, str] = {}

    def walk(node: TocEntry):
        node.anchor_id = make_anchor_id(node.title)
        anchors[node.page] = node.anchor_id
        for child in node.children:
            walk(child)

    for ch in chapters:
        walk(ch)

    pages = sorted(anchors.keys())
    for i in range(1, len(pages)):
        for p in range(pages[i - 1] + 1, pages[i]):
            anchors[p] = anchors[pages[i - 1]]
    return anchors


def extract_link_map(doc: pymupdf.Document) -> dict:
    link_map = {}
    for pn in range(len(doc)):
        page = doc[pn]
        pgnum = pn + 1
        for link in page.get_links():
            rect = link["from"]
            key = (
                pgnum,
                round(rect.x0, 1),
                round(rect.y0, 1),
                round(rect.x1, 1),
                round(rect.y1, 1),
            )
            if link["kind"] == 1:
                link_map[key] = {"page": link.get("page", 0) + 1}
            elif link["kind"] == 2:
                link_map[key] = {"uri": link["uri"]}
    return link_map


def token_to_md(tok: Token, link_map: dict, anchor_map: dict[int, str]) -> str:
    text = tok.text

    k = (
        tok.page,
        round(tok.bbox[0], 1),
        round(tok.bbox[1], 1),
        round(tok.bbox[2], 1),
        round(tok.bbox[3], 1),
    )
    if k in link_map:
        dest = link_map[k]
        if "page" in dest:
            anchor = anchor_map.get(dest["page"], "")
            if anchor:
                rel = _chapter_from_page(dest["page"])
                return f"[{text.strip()}]({rel}#{anchor})"
        elif "uri" in dest:
            return f"[{text.strip()}]({dest['uri']})"

    if tok.is_bold and tok.is_italic:
        return f"***{text}***"
    if tok.is_bold:
        return f"**{text}**"
    if tok.is_italic:
        return f"*{text}*"
    if tok.is_mono:
        return f"`{text}`"
    return text


def _chapter_from_page(page: int) -> str:
    return ""
