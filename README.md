# stm32-mdbook

Convert the STM32 reference manual RM0090 into an [mdbook](https://github.com/rust-lang/mdBook).

![Screenshot](./screenshot.png)

## Requirements

- Python 3.11+ with [uv](https://docs.astral.sh/uv/)
- [mdBook](https://rust-lang.github.io/mdBook/guide/installation.html)

## Usage

1. [Download the PDF from ST's website](https://www.st.com/resource/en/reference_manual/dm00031020-stm32f405-415-stm32f407-417-stm32f427-437-and-stm32f429-439-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf) and place it as `stm32-manual.pdf` in the project root.
2. Install Python dependencies:
   ```sh
   uv sync
   ```
3. Run the conversion:
   ```sh
   uv run main.py
   ```
4. Build the book:
   ```sh
   mdbook build mdbook
   ```
5. Open `mdbook/book/index.html` in your browser.

## What it does

- Extracts the table of contents from PDF bookmarks
- Converts register bitfields, tables, notes, and cross-references to markdown
- Generates a `SUMMARY.md` with a two-level chapter/section structure

## License

MIT
