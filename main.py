"""STM32F4 Reference Manual (RM0090) PDF to mdbook converter.

Usage:
    uv run python main.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stm32_mdbook.cli import main

main()
