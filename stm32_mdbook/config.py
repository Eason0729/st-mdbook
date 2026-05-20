import re
from pathlib import Path

PDF_PATH = "./stm32-manual.pdf"
OUTPUT_DIR = Path("/project/eason/stm32-mdbook/mdbook")
SRC_DIR = OUTPUT_DIR / "src"

HEADING_SPECS = [
    (re.compile(r".*Bold,?$"), 15.5, 17.0, 2),
    (re.compile(r".*Bold,?$"), 13.5, 15.0, 3),
    (re.compile(r".*Bold,?$"), 11.5, 13.0, 4),
    (re.compile(r".*Bold,?$"), 10.5, 11.5, 4),
]

SKIP_HEADING_PATTERNS = [
    re.compile(r"^(Table|Figure)\s+\d+"),
    re.compile(r"^(Bit\s*\d|Bits\s*\d|Reserved)"),
    re.compile(r"^(0x[0-9a-fA-F]+:|\d+x)"),
]

FIRST_CONTENT_PAGE = 57
