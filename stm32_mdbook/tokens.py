from __future__ import annotations

import re

import pymupdf

from stm32_mdbook.models import Token


def extract_tokens(
    doc: pymupdf.Document, start_page: int, end_page: int
) -> list[Token]:
    tokens = []
    for pn in range(start_page - 1, min(end_page, len(doc))):
        page = doc[pn]
        page_num = pn + 1
        blocks = page.get_text("dict")["blocks"]
        for block in blocks:
            if "lines" not in block:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    text = span["text"]
                    if not text.strip():
                        continue
                    tok = Token(
                        text=text,
                        font=span["font"],
                        size=span["size"],
                        flags=span["flags"],
                        bbox=tuple(span["bbox"]),
                        color=span["color"],
                        page=page_num,
                    )
                    if not _is_chrome(tok):
                        tokens.append(tok)
        tokens.append(
            Token(
                text="",
                font="",
                size=0,
                flags=0,
                bbox=(0, 0, 0, 9999),
                color=0,
                page=page_num,
            )
        )
    return tokens


def _is_chrome(tok: Token) -> bool:
    y = tok.y_start
    if y < 70 or y > 740:
        return True
    text = tok.text.strip()
    if re.match(r"^\d+/\d+$", text):
        return True
    if text == "RM0090" or text == "RM0090 Rev 21":
        return True
    if re.match(r"^\d{1,4}$", text) and tok.size <= 10:
        return True
    return False
