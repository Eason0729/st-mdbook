from __future__ import annotations

from typing import Optional

from stm32_mdbook.config import HEADING_SPECS, SKIP_HEADING_PATTERNS
from stm32_mdbook.models import Token
from stm32_mdbook.text import line_text


def detect_heading_level(line: list[Token]) -> Optional[int]:
    if not line:
        return None
    tokens = [t for t in line if t.text.strip()]
    if not tokens:
        return None
    text = line_text(line).strip()
    if len(text) < 4 or len(text) > 120:
        return None
    for pat in SKIP_HEADING_PATTERNS:
        if pat.match(text):
            return None

    levels = set()
    for t in tokens:
        for font_pat, lo, hi, lvl in HEADING_SPECS:
            if font_pat.match(t.font) and lo <= t.size <= hi:
                levels.add(lvl)
                break
    if len(levels) == 1:
        return levels.pop()
    return None
