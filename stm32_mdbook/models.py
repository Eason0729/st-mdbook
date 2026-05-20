from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TocEntry:
    level: int
    title: str
    page: int
    children: list[TocEntry] = field(default_factory=list)
    parent: Optional[TocEntry] = None
    page_end: int = 0
    anchor_id: str = ""
    filename: str = ""

    @property
    def chapter_num(self) -> int:
        node = self if self.level == 1 else self.parent
        return _chapter_number(node.title) if node else 0


def _chapter_number(title: str) -> int:
    m = re.match(r"(\d+)", title.strip())
    return int(m.group(1)) if m else 0


@dataclass
class Token:
    text: str
    font: str
    size: float
    flags: int
    bbox: tuple
    color: int
    page: int

    @property
    def is_bold(self) -> bool:
        return bool(self.flags & 16)

    @property
    def is_italic(self) -> bool:
        return bool(self.flags & 2)

    @property
    def is_mono(self) -> bool:
        return "Courier" in self.font or "Mono" in self.font

    @property
    def y_start(self) -> float:
        return self.bbox[1]

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def x1(self) -> float:
        return self.bbox[2]


@dataclass
class Block:
    kind: str
    lines: list[list[Token]]
    level: int = 0
    text: str = ""
