"""Build two documents that are NOT form 283, to test how the pipeline behaves out of scope.

    uv run python -m part1.eval.make_non283_samples     # -> part1/eval/samples/non283_*.pdf

* non283_instructions.pdf - page 2 of a real sample: the form's instructions page. It still carries
  the "בל/283" footer, so it tests that one marker alone is not enough.
* non283_invoice.pdf - an unrelated generated document (an English invoice). The Hebrew case is covered
  by the instructions page, which is entirely Hebrew.
"""

from pathlib import Path

import pymupdf

from shared.config import REPO_ROOT

OUT_DIR = Path(__file__).parent / "samples"


def build() -> list[Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    instructions = OUT_DIR / "non283_instructions.pdf"
    with pymupdf.open(REPO_ROOT / "phase1_data" / "283_ex1.pdf") as src, pymupdf.open() as doc:
        doc.insert_pdf(src, from_page=1, to_page=1)
        doc.save(instructions, garbage=3, deflate=True)

    invoice = OUT_DIR / "non283_invoice.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        lines = [
            ("INVOICE #4821", 20), ("Blue Harbor Design Ltd.", 12), ("12 Hanamal St, Haifa", 11),
            ("Date: 05/11/2024", 11), ("Bill to: Northwind Traders", 11), ("", 11),
            ("Logo design ............................ 2,400.00 ILS", 11),
            ("Website mockups ........................ 3,150.00 ILS", 11),
            ("VAT 17% .................................. 943.50 ILS", 11),
            ("Total due ............................... 6,493.50 ILS", 12), ("", 11),
            ("Payment within 30 days. Thank you for your business.", 10),
        ]
        y = 72
        for text, size in lines:
            page.insert_text((72, y), text, fontname="helv", fontsize=size)
            y += size + 10
        doc.save(invoice, garbage=3, deflate=True)
    return [instructions, invoice]


if __name__ == "__main__":
    for path in build():
        print(path)
