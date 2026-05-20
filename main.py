"""Convert STM32F4 Reference Manual (RM0090) PDF to mdbook.

Two-layer ToC: L1=Chapter, L2=Section (from PDF bookmarks).
Sub-headings detected by font style, content converted to markdown:
  - Register bitfields → GFM tables
  - Notes/Cautions/Warnings → blockquotes
  - Data tables → GFM tables
  - Cross-reference links → mdbook internal anchors
"""

import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pdfplumber
import pymupdf

PDF_PATH = "./stm32-manual.pdf"
OUTPUT_DIR = Path("/project/eason/stm32-mdbook/mdbook")
SRC_DIR = OUTPUT_DIR / "src"
DIAGRAMS_DIR = SRC_DIR / "diagrams"

# Lazy-loaded pdfplumber document
_pdfplumber_doc: Optional["pdfplumber.PDF"] = None


def _get_pdfplumber():
    global _pdfplumber_doc
    if _pdfplumber_doc is None:
        _pdfplumber_doc = pdfplumber.open(PDF_PATH)
    return _pdfplumber_doc


# ═══════════════════════════════════════════════════════════════════════
#  TOC Parsing
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class TocEntry:
    level: int
    title: str
    page: int  # 1-indexed
    children: list["TocEntry"] = field(default_factory=list)
    parent: Optional["TocEntry"] = None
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
    # L1: chapters 1-41, plus frontmatter (page 57: 1 Documentation conventions)
    # We skip entries before page 57 (cover/index TOC)
    chapters = []
    for ch in root.children:
        if ch.level == 1 and ch.page >= 57:
            chapters.append(ch)
    _compute_page_ranges(root, len(doc))
    return chapters


def _compute_page_ranges(root: TocEntry, total_pages: int) -> int:
    """Compute page_end for each entry using the next sibling's start page as boundary."""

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

    # Ensure each node covers at least its own page
    def _ensure_min_page(node: TocEntry):
        if node.page_end < node.page:
            node.page_end = node.page + 1
        for child in node.children:
            _ensure_min_page(child)

    _ensure_min_page(root)
    return total_pages


# ═══════════════════════════════════════════════════════════════════════
#  Anchor & Link Helpers
# ═══════════════════════════════════════════════════════════════════════


def make_anchor_id(title: str) -> str:
    text = title.strip()
    text = re.sub(r"[^\w\s\-]", "", text)
    text = re.sub(r"\s+", "-", text)
    text = text.lower().strip("-")
    text = text.replace(".", "")
    return text


def build_anchor_map(chapters: list[TocEntry]) -> dict[int, str]:
    """Map page number → nearest heading anchor_id."""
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
    """Build (page, x0, y0, x1, y1) → dest for all link annotations."""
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


# ═══════════════════════════════════════════════════════════════════════
#  Per-page Content Extraction
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class Token:
    """A single text span with position and style info."""

    text: str
    font: str
    size: float
    flags: int
    bbox: tuple  # (x0, y0, x1, y1)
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


def extract_tokens(
    doc: pymupdf.Document, start_page: int, end_page: int
) -> list[Token]:
    """Extract all visible text tokens from a page range (1-indexed inclusive)."""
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
        # Add page boundary marker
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
    """Filter out page headers/footers.

    Layout (y-coordinates):
      - y <  70:  running header bar (RM0090, chapter title, page number)
      - y >  740: footer bar (RM0090, page/total)
      - y 70-85: top-of-page continuation text / figure captions (sometimes)
    """
    y = tok.y_start
    if y < 70 or y > 740:
        return True
    text = tok.text.strip()
    if re.match(r"^\d+/\d+$", text):
        return True
    if text == "RM0090" or text == "RM0090 Rev 21":
        return True
    if re.match(r"^\d{1,4}$", text) and tok.size <= 10:
        return True  # leftover page numbers
    return False


# ═══════════════════════════════════════════════════════════════════════
#  Line Grouping
# ═══════════════════════════════════════════════════════════════════════


def group_tokens_into_lines(tokens: list[Token]) -> list[list[Token]]:
    """Group tokens by proximity in y-coordinate."""
    if not tokens:
        return []
    lines = []
    current = [tokens[0]]
    for t in tokens[1:]:
        if t.text == "" and t.y_start > 1000:
            # Page boundary marker
            if current:
                lines.append(current)
            current = [t]
            continue
        if current and current[-1].text == "":
            lines.append(current)
            current = [t]
            continue
        last_y = current[-1].y_start
        cur_y = t.y_start
        if abs(cur_y - last_y) < 4:
            current.append(t)
        else:
            if current and current[0].text:
                lines.append(current)
            current = [t]
    if current and (current[0].text or len(lines) > 0):
        lines.append(current)
    return lines


def line_text(line: list[Token]) -> str:
    """Reconstruct line text with intelligent spacing between tokens."""
    parts = []
    prev_x1 = None
    for t in line:
        if not t.text:
            continue
        x0 = t.x0
        if prev_x1 is not None and x0 - prev_x1 > 2:
            parts.append(" ")
        parts.append(t.text)
        prev_x1 = t.x1
    return "".join(parts)


def line_page(line: list[Token]) -> int:
    for t in line:
        if t.page > 0:
            return t.page
    return 0


def is_page_break(line: list[Token]) -> bool:
    return len(line) == 1 and line[0].text == ""


# ═══════════════════════════════════════════════════════════════════════
#  Heading Detection
# ═══════════════════════════════════════════════════════════════════════


HEADING_SPECS = [
    # (font_pattern, min_size, max_size, md_level)
    (
        re.compile(r".*Bold,?$"),
        15.5,
        17.0,
        2,
    ),  # Chapter title on page (H2 after initial H1)
    (re.compile(r".*Bold,?$"), 13.5, 15.0, 3),  # Section sub-heading
    (re.compile(r".*Bold,?$"), 11.5, 13.0, 4),  # Register-group heading
    (re.compile(r".*Bold,?$"), 10.5, 11.5, 4),  # Register sub-heading
]

SKIP_HEADING_PATTERNS = [
    re.compile(r"^(Table|Figure)\s+\d+"),
    re.compile(r"^(Bit\s*\d|Bits\s*\d|Reserved)"),
    re.compile(r"^(0x[0-9a-fA-F]+:|\d+x)"),  # Enum value
]


def detect_heading_level(line: list[Token]) -> Optional[int]:
    """Return md heading level (2-4) for a font-styled heading, or None."""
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


# ═══════════════════════════════════════════════════════════════════════
#  Register Bitfield → Markdown Table
# ═══════════════════════════════════════════════════════════════════════


REGBIT_FULL_HEADER_RE = re.compile(
    r"31\s+30\s+29\s+28\s+27\s+26\s+25\s+24\s+23\s+22\s+21\s+20\s+19\s+18\s+17\s+16\s+15\s+14\s+13\s+12\s+11\s+10\s+9\s+8\s+7\s+6\s+5\s+4\s+3\s+2\s+1\s+0"
)

REGBIT_HALF_HEADER_RE = re.compile(
    r"15\s+14\s+13\s+12\s+11\s+10\s+9\s+8\s+7\s+6\s+5\s+4\s+3\s+2\s+1\s+0"
)

REGBIT_ACCESS_RE = re.compile(r"^[rws\d\s]+$")

REGBIT_DESC_RE = re.compile(r"^(Bit)s?\s+(\d+(?:[:]\d+)?)\s*(.+)?", re.IGNORECASE)

REGBIT_SINGLE_RE = re.compile(r"^(Bit)\s+(\d+)\s*([^:]+?):?\s*(.*)")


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
    """Convert 'Bit N Description' lines into a markdown table."""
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


# ═══════════════════════════════════════════════════════════════════════
#  Table Extraction (pdfplumber hybrid)
# ═══════════════════════════════════════════════════════════════════════


TABLE_PATTERN = re.compile(r"^(Table)\s+(\d+)[.:]\s*(.+)", re.IGNORECASE)
REGISTER_MAP_RE = re.compile(r"register\s*map", re.IGNORECASE)


def is_table_caption(text: str) -> bool:
    return TABLE_PATTERN.match(text) is not None


def is_register_map_caption(text: str) -> bool:
    return bool(REGISTER_MAP_RE.search(text))


def prefetch_tables(
    start_page: int, end_page: int
) -> dict[int, list[list[list[str | None]]]]:
    """Use pdfplumber to extract all tables for a page range.

    Returns: dict[page_num -> list of tables], where each table is list[list[str|None]].
    """
    pd = _get_pdfplumber()
    result: dict[int, list[list[list[str | None]]]] = {}
    for pn in range(start_page - 1, end_page):
        if pn >= len(pd.pages):
            break
        page = pd.pages[pn]
        tables = page.extract_tables()
        if tables:
            # Clean None-rows from table edges
            cleaned = []
            for tbl in tables:
                ct = _clean_plumber_table(tbl)
                if ct and len(ct) >= 2:
                    cleaned.append(ct)
            if cleaned:
                result[pn + 1] = cleaned  # 1-indexed
    return result


def _clean_plumber_table(tbl: list[list[str | None]]) -> list[list[str | None]]:
    """Remove all-None header/footer rows and trailing empty columns."""
    if not tbl:
        return []
    # Remove all-None rows
    rows = [r for r in tbl if r and any(c is not None and str(c).strip() for c in r)]
    if not rows:
        return []
    # Trim trailing None columns
    col_count = max(
        max(i for i, c in enumerate(r) if c is not None and str(c).strip()) + 1
        if r
        else 0
        for r in rows
    )
    rows = [r[:col_count] for r in rows]
    # Also trim leading all-None columns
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
    """Convert a pdfplumber table to GFM markdown."""
    if not plumber_rows or len(plumber_rows) < 1:
        return f"\n**Table {table_num}.** {caption}\n\n"

    out = [f"\n**Table {table_num}.** {caption}\n"]

    # Determine column count
    ncols = max(len(r) for r in plumber_rows)

    # If first row has less cols than later rows, treat it as a merged sub-header
    # and insert a blank row above it
    data_start = 0
    if ncols > 0 and len(plumber_rows[0]) < ncols:
        out.append("")
        out.append(
            "| " + " | ".join(_cell_text(c) or "" for c in plumber_rows[0]) + " |"
        )
        out.append("|" + "|".join([" --- " for _ in range(len(plumber_rows[0]))]) + "|")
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
    """Clean a table cell value for markdown. Returns None for empty/merged cells."""
    if val is None:
        return ""
    s = str(val).strip()
    return s.replace("\n", " ").replace("|", "\\|") if s else ""


def find_plumber_table(
    page: int, prefetched: dict[int, list[list[list[str | None]]]], caption: str
) -> tuple[list[list[str | None]] | None, int]:
    """Find the pdfplumber table for a given caption. Returns (rows, table_index).

    Falls back to page-only match if caption doesn't match.
    """
    tables = prefetched.get(page, [])
    if not tables:
        return None, 0

    # Check if this is a register map — skip pdfplumber, use pymupdf path
    if is_register_map_caption(caption):
        return None, 0

    # Try matching by table number in caption
    m = TABLE_PATTERN.match(caption)
    if m:
        table_num = int(m.group(2))
        # Simple approach: use the nth table on the page
        # Most pages have 1-2 tables, and they're in order
        idx = min(table_num % 10 - 1, len(tables) - 1)
        if idx >= 0:
            return tables[idx], idx

    # Fallback: if only one table on page, use it
    if len(tables) == 1:
        return tables[0], 0

    return None, 0


def skip_table_body_lines(lines: list[list["Token"]], start: int, page: int) -> int:
    """Skip past the raw table body lines after a pdfplumber table was emitted.

    Returns the new index i (first non-table line).
    """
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
        # Stop if this is flowing prose: 6+ words with 3+ lowercase-starting
        words = [w for w in lt.split() if len(w) > 1]
        if len(words) >= 6:
            lo_count = sum(1 for w in words if w and w[0].islower())
            if lo_count >= 3:
                break
        i += 1
    return i


def _fallback_table_to_md(
    table_block: list[list["Token"]], cap: str, table_num: str
) -> str | None:
    """Fallback table renderer when pdfplumber fails. Renders the raw text in a code block."""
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


# ═══════════════════════════════════════════════════════════════════════
#  Note Block
# ═══════════════════════════════════════════════════════════════════════


NOTE_RE = re.compile(r"^(Note|Caution|Warning)[:\s]+(.+)", re.IGNORECASE)


def is_note_start(text: str) -> Optional[str]:
    """Returns 'Note', 'Caution', or 'Warning' if text starts with one, else None."""
    m = NOTE_RE.match(text)
    return m.group(1).capitalize() if m else None


# ═══════════════════════════════════════════════════════════════════════
#  Section X.Y.Z reference → mdbook anchor
# ═══════════════════════════════════════════════════════════════════════


SECTION_REF_RE = re.compile(
    r"^Section\s+(\d+(?:\.\d+)+(?::\s*\w+)?)\s+on\s+page\s+\d+", re.IGNORECASE
)


# ═══════════════════════════════════════════════════════════════════════
#  Token → Inline Markdown
# ═══════════════════════════════════════════════════════════════════════


def token_to_md(tok: Token, link_map: dict, anchor_map: dict[int, str]) -> str:
    """Convert a single token to inline markdown, resolving links."""
    text = tok.text

    # Check for link annotation on this span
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
    """Filename of the chapter containing a given page. Populated later."""
    return ""  # placeholder, resolved in final pass


# ═══════════════════════════════════════════════════════════════════════
#  Main Conversion: Lines → Markdown
# ═══════════════════════════════════════════════════════════════════════


def _is_diagram_like(lines_slice: list[list[Token]]) -> bool:
    """Detect if a run of short lines looks like an ASCII diagram/block diagram."""
    if len(lines_slice) < 5:
        return False
    short_count = 0
    total = 0
    for ln in lines_slice:
        text = line_text(ln).strip()
        if not text:
            continue
        total += 1
        # Diagram lines: short, mostly uppercase/monospace, or have diagram characters
        is_short = len(text) < 55
        is_upperish = text.upper() == text or re.search(r"[|+\-~=]{3,}", text)
        is_diagram_symbol = re.match(r"^[A-Z\d_\s\-+|=~<>\\/]+$", text)
        if is_short and (is_upperish or is_diagram_symbol):
            short_count += 1
    return total >= 6 and short_count >= total * 0.6


def convert_lines_to_md(
    lines: list[list[Token]],
    toc_entries: list[TocEntry],
    chapter_title: str,
    link_map: dict,
    anchor_map: dict[int, str],
    prefetched_tables: dict[int, list[list[list[str | None]]]] | None = None,
) -> str:
    """Convert sorted lines of tokens into markdown for a chapter."""
    out: list[str] = []
    out.append(f"# {chapter_title}\n")

    if prefetched_tables is None:
        prefetched_tables = {}

    chapter_title_lower = chapter_title.lower().strip()

    # Collect all known titles from the TOC tree for matching
    known_titles: dict[str, int] = {}
    for entry in toc_entries:
        for child in entry.children:
            known_titles[child.title.lower().strip()] = child.level + 1
            for grandchild in child.children:
                known_titles[grandchild.title.lower().strip()] = grandchild.level + 1

    # Also collect known section numbers (e.g. "13.4")
    numbered: dict[str, int] = {}
    for entry in toc_entries:
        for child in entry.children:
            m = re.match(r"^(\d+(?:\.\d+)*)\s", child.title)
            if m:
                numbered[m.group(1)] = child.level + 1

    i = 0
    prev_blank = False
    page = 0

    # Collect parent chapter title patterns for dedup
    parent_chapter_number = ""
    m = re.match(r"^(\d+)\.", chapter_title)
    if m:
        parent_chapter_number = m.group(1)

    # Also get the full chapter title from toc_entries
    parent_chapter_titles: set[str] = set()
    for entry in toc_entries:
        if entry.parent and entry.level == 2:
            parent_chapter_titles.add(entry.parent.title.lower().strip())

    while i < len(lines):
        line = lines[i]

        if is_page_break(line):
            page = line[0].page if line[0].page else page
            out.append(f"\n<!-- page {page} -->\n")
            i += 1
            prev_blank = True
            continue

        text = line_text(line).strip()
        if not text:
            if not prev_blank:
                out.append("")
                prev_blank = True
            i += 1
            continue

        # Normalized text for matching (collapse whitespace)
        text_norm = re.sub(r"\s+", " ", text).strip()
        text_lower = text_norm.lower()

        page = line_page(line)

        # --- Check for TOC-matched heading ---
        num_match = re.match(r"^(\d+(?:\.\d+)+)\s+(.+)$", text_norm)
        toc_level = None
        if num_match:
            num = num_match.group(1)
            if num in numbered:
                toc_level = numbered[num]

        if toc_level is None:
            if text_lower in known_titles:
                toc_level = known_titles[text_lower]

        # Skip duplicate chapter title (appears as heading on first page)
        if toc_level == 2 and text_lower == chapter_title_lower:
            i += 1
            continue

        # Skip parent chapter headings in section files
        if parent_chapter_titles and text_lower in parent_chapter_titles:
            i += 1
            continue

        if toc_level:
            out.append("")
            out.append(f"{'#' * toc_level} {text_norm}")
            out.append("")
            prev_blank = True
            i += 1
            continue

        # --- Check for font-based heading ---
        fh = detect_heading_level(line)
        if fh:
            # Skip duplicate chapter title
            if fh == 2 and text_lower == chapter_title_lower:
                i += 1
                continue
            # Skip parent chapter title in section file
            if fh == 2 and text_lower in parent_chapter_titles:
                i += 1
                continue
            out.append("")
            out.append(f"{'#' * fh} {text_norm}")
            out.append("")
            prev_blank = True
            i += 1
            continue

        # --- Check for register map / bitfield header ---
        if is_register_map_row(text_norm):
            i += 1
            while i < len(lines):
                lt = line_text(lines[i]).strip()
                if is_access_row(lt):
                    i += 1
                    continue
                if lt == "":
                    i += 1
                    continue
                break
            bit_descs = []
            while i < len(lines):
                lt = line_text(lines[i]).strip()
                m = REGBIT_DESC_RE.match(lt)
                if m:
                    bit_descs.append(lt)
                    i += 1
                else:
                    if (
                        lt
                        and not detect_heading_level(lines[i])
                        and not is_table_caption(lt)
                        and not is_note_start(lt)
                        and not is_page_break(lines[i])
                    ):
                        bit_descs.append(lt)
                        i += 1
                    else:
                        break
            if bit_descs:
                out.append(convert_bit_descriptions_to_table(bit_descs))
                prev_blank = True
            continue

        # --- Check for note/caution/warning ---
        note_prefix = is_note_start(text_norm)
        if note_prefix:
            out.append("")
            m = NOTE_RE.match(text_norm)
            body = m.group(2).strip() if m else text_norm
            note_lines = [body]
            i += 1
            while i < len(lines):
                lt = line_text(lines[i]).strip()
                if not lt:
                    i += 1
                    break
                if detect_heading_level(lines[i]) or is_table_caption(lt):
                    break
                if is_note_start(lt):
                    break
                note_lines.append(lt)
                i += 1
            out.append(f"> **{note_prefix}:** {' '.join(note_lines)}")
            out.append("")
            prev_blank = True
            continue

        # --- Check for table caption ---
        if is_table_caption(text_norm):
            m = TABLE_PATTERN.match(text_norm)
            table_num = m.group(2)
            cap = m.group(3)
            plumber_rows, _ = find_plumber_table(page, prefetched_tables, text_norm)
            if plumber_rows:
                out.append(plumber_table_to_md(cap, table_num, plumber_rows))
                i = skip_table_body_lines(lines, i + 1, page)
                prev_blank = True
                continue

            # Fallback: old heuristic for tables pdfplumber missed
            table_block = [line]
            i += 1
            while i < len(lines):
                lt = line_text(lines[i]).strip()
                if not lt:
                    break
                parts_lt = re.split(r"\s{2,}", lt)
                i += 1
            tbl_md = _fallback_table_to_md(table_block, cap, table_num)
            if tbl_md:
                out.append(tbl_md)
            else:
                out.append(text_norm)
            prev_blank = True
            continue

        # --- Check for ASCII diagram block ---
        if _is_diagram_like(lines[i : i + 8]):
            diagram_lines = []
            diagram_lines.append(text_norm)
            i += 1
            while i < len(lines):
                lt = line_text(lines[i]).strip()
                if not lt:
                    break
                if _is_diagram_like([lines[i]]):
                    diagram_lines.append(lt)
                    i += 1
                elif len(lt) < 60:
                    diagram_lines.append(lt)
                    i += 1
                else:
                    break
            if len(diagram_lines) > 4:
                out.append("")
                out.append("```text")
                for dl in diagram_lines:
                    out.append(dl)
                out.append("```")
                out.append("")
                prev_blank = True
                continue

        # --- Check for bullet list items ---
        if (
            text_norm.startswith("•")
            or text_norm.startswith("–")
            or text_norm.startswith("—")
        ):
            out.append(f"- {text_norm[1:].strip()}")
            prev_blank = False
            i += 1
            continue

        # --- Check for lettered/numbered list ---
        lm = re.match(r"^([a-z])\)\s+(.+)", text_norm)
        if lm:
            out.append(f"1. {lm.group(2)}")
            prev_blank = False
            i += 1
            continue

        # --- Ordinary text line ---
        md_parts = []
        for tok in line:
            if tok.text.strip():
                md_parts.append(token_to_md(tok, link_map, anchor_map))

        result = "".join(md_parts).strip()
        result = re.sub(r"\s{2,}", " ", result)

        if result:
            out.append(result)
            prev_blank = False
        i += 1

    result = "\n".join(out)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result


# ═══════════════════════════════════════════════════════════════════════
#  File Generation
# ═══════════════════════════════════════════════════════════════════════


def generate_mdbook(
    chapters: list[TocEntry],
    doc: pymupdf.Document,
    anchor_map: dict[int, str],
    link_map: dict,
):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SRC_DIR.mkdir(parents=True, exist_ok=True)
    DIAGRAMS_DIR.mkdir(parents=True, exist_ok=True)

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
            prefetched = prefetch_tables(ch.page, ch.page_end)
            md_text = convert_lines_to_md(
                lines,
                list(ch.children),
                ch.title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
            )
        elif len(sections) == 1:
            tokens = extract_tokens(doc, sections[0].page, sections[0].page_end)
            lines = group_tokens_into_lines(tokens)
            prefetched = prefetch_tables(sections[0].page, sections[0].page_end)
            md_text = convert_lines_to_md(
                lines,
                [sections[0]] + sections[0].children,
                sections[0].title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
            )
        else:
            # Multi-section chapter: intro page with brief chapter overview
            intro_lines = [f"# {ch.title}"]
            intro_lines.append("")
            for sec in sections:
                intro_lines.append(f"- [{sec.title}](./{_section_filename(sec)})")
            intro_lines.append("")
            md_text = "\n".join(intro_lines)

        index_path = ch_dir / "index.md"
        index_path.write_text(md_text, encoding="utf-8")
        print(f"    {ch.filename}")

        for idx, sec in enumerate(sections):
            sec_filename = _section_filename(sec)
            sec_relpath = f"{ch_dir_name}/{sec_filename}"

            # TOC entries within this section for heading matching
            all_in_section = [sec] + sec.children

            start_page = sec.page
            end_page = sec.page_end

            tokens = extract_tokens(doc, start_page, end_page)
            lines = group_tokens_into_lines(tokens)

            # Prefetch pdfplumber tables for this page range
            prefetched = prefetch_tables(start_page, end_page)

            md_text = convert_lines_to_md(
                lines,
                all_in_section,
                sec.title,
                link_map,
                anchor_map,
                prefetched_tables=prefetched,
            )

            filepath = SRC_DIR / sec_relpath
            filepath.write_text(md_text, encoding="utf-8")
            total_sections += 1
            print(f"    {sec_relpath} ({len(md_text):,} chars)")

    # SUMMARY.md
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

    # book.toml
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
    """Generate filename for a section within its chapter directory."""
    num = sec.title.strip().split()[0]
    num_clean = re.sub(r"[^\w\-\.]", "", num)
    base = make_anchor_id(sec.title)
    return f"{num_clean}_{base}.md"


def _sidebar_label(title: str) -> str:
    """Strip leading section number for sidebar display.

    '3.4 Embedded flash memory...' → 'Embedded flash memory...'
    """
    return re.sub(r"^\d+(?:\.\d+)*\s+", "", title).strip()


# ═══════════════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════════════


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
    print("\nDone! Run: cd mdbook && mdbook build")


if __name__ == "__main__":
    main()
