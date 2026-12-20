"""Build an English-filled form 283 from the blank template (phase1_data/283_raw.pdf).

    uv run python -m part1.eval.make_english_form      # -> part1/eval/samples/283_en.pdf

Typed English values are overlaid on page 1 at the same positions the filled samples use
(coordinates in inches, taken from Document Intelligence output of ex1/ex2: same template).
Digits go one per box. Checkboxes are ticked with an X. Different options from the Hebrew samples
are ticked on purpose: female, road accident at work, Maccabi (plus the generic "member" box).
The matching ground truth is part1/eval/ground_truth/283_en.json.
"""

from pathlib import Path

import pymupdf

from shared.config import REPO_ROOT

OUT = Path(__file__).parent / "samples" / "283_en.pdf"
PT = 72  # points per inch
FONT_SIZE = 10.5

# Free text: (value, left x, bottom y) in inches.
TEXT = [
    ("Cohen", 5.70, 3.50),                     # last name
    ("Daniel", 3.50, 3.50),                    # first name
    ("Herzl", 5.70, 4.82),                     # street
    ("25", 4.90, 4.82),                        # house number
    ("B", 4.47, 4.82),                         # entrance
    ("7", 3.50, 4.82),                         # apartment
    ("Haifa", 1.50, 4.82),                     # city
    ("3303125", 0.66, 4.82),                   # postal code
    ("03.11.2024", 5.88, 6.09),                # "בתאריך" line (injury date, written again)
    ("14:20", 4.45, 6.09),                     # time of injury
    ("Graphic designer", 0.85, 6.07),          # job type
    ("12 Hanamal St, Haifa", 0.70, 6.93),      # accident address
    ("Slipped on a wet staircase while carrying equipment.", 0.88, 7.19),  # description
    ("Right ankle", 4.80, 7.73),               # injured body part
    ("Daniel Cohen", 5.72, 9.20),              # applicant name (שם המבקש)
    ("D. Cohen", 0.85, 9.22),                  # signature line
]

# Digit boxes: (digits, x of first box, slot width, bottom y, boxes to skip at the start).
DIGITS = [
    ("10112024", 2.90, 0.220, 1.42, 0),        # receipt date at clinic (top-right box)
    ("05112024", 0.84, 0.224, 1.40, 0),        # form filling date (top-left box)
    ("03112024", 3.40, 0.204, 2.52, 0),        # date of injury
    ("123456782", 0.93, 0.240, 3.56, 0),       # ID number
    ("14071988", 2.34, 0.203, 4.04, 0),        # date of birth
    ("48123456", 4.95, 0.203, 5.37, 1),        # landline: first box holds the printed 0
    ("541234567", 1.35, 0.210, 5.37, 1),       # mobile: first box holds the printed 0
]

# Checkbox rectangles to tick, in inches (left, top, right, bottom).
TICKS = [
    (6.32, 3.90, 6.47, 4.06),   # נקבה (female)
    (6.06, 6.38, 6.21, 6.52),   # ת. דרכים בעבודה (road accident at work)
    (7.28, 9.81, 7.43, 9.96),   # הנפגע חבר בקופת חולים (member)
    (4.32, 9.81, 4.47, 9.96),   # מכבי
]


def build(out: Path = OUT) -> Path:
    with pymupdf.open(REPO_ROOT / "phase1_data" / "283_raw.pdf") as doc:
        page = doc[0]
        for value, x, y in TEXT:
            page.insert_text((x * PT, y * PT - 2), value, fontname="helv", fontsize=FONT_SIZE, color=(0, 0, 0))
        for digits, x0, slot, y, skip in DIGITS:
            for i, ch in enumerate(digits, start=skip):
                page.insert_text(((x0 + i * slot + slot * 0.3) * PT, y * PT - 2), ch, fontname="cour",
                                 fontsize=11, color=(0, 0, 0))
        for left, top, right, bottom in TICKS:
            r = pymupdf.Rect(left * PT + 1.5, top * PT + 1.5, right * PT - 1.5, bottom * PT - 1.5)
            page.draw_line(r.tl, r.br, color=(0, 0, 0), width=1.6)
            page.draw_line(r.tr, r.bl, color=(0, 0, 0), width=1.6)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
    return out


if __name__ == "__main__":
    print(build())
