"""Geometry-based views of the OCR result, built for the extraction prompt and the checkbox rules.

DI's markdown reading order is unreliable on this form: labels and values drift apart
(e.g. "תאריך לידה" lands next to the ID digits) and a checkbox glyph sometimes precedes,
sometimes follows its label. Two deterministic views fix that:

* `layout_rows`     - every line and checkbox grouped into visual rows, top-to-bottom and
                      right-to-left (Hebrew reading order), with x-ranges as % of page width so
                      the LLM can align a value under its label.
* `checkbox_labels` - each selection mark paired with its label. On form 283 the box sits
                      immediately to the RIGHT of its label, so the label is the nearest line that
                      overlaps the box vertically and ends at or just left of it.

Robustness on unseen inputs (scans, other DPIs, skew):
* coordinates are normalised to % of page size (PDF inches and image pixels compare alike);
* the page is de-skewed using DI's detected `angle` before any geometry;
* a pairing is marked `ambiguous` - and callers must not trust it - when no label is close
  enough, two labels are about equally close, or DI is unsure whether the box is ticked.
"""

import math
from dataclasses import dataclass
from statistics import median

from part1.ocr import OcrResult, Polygon

# Max horizontal gap between a box and its label, and allowed overlap, in % of page width.
# On the samples the real gap is 0-1.5%; the next nearest text is >= 5% away.
MAX_LABEL_GAP = 3.0
LABEL_OVERLAP_TOLERANCE = 1.0
# A second candidate within this distance of the best one makes the pairing ambiguous.
AMBIGUITY_MARGIN = 1.0
# Minimum vertical overlap between box and label, as a fraction of the smaller height.
MIN_VERTICAL_OVERLAP = 0.4
# Below this DI selection-mark confidence the ticked/unticked state is not trusted.
MIN_MARK_CONFIDENCE = 0.6


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    @property
    def y_center(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def vertical_overlap(self, other: "Box") -> float:
        """Overlap as a fraction of the smaller box's height (0..1)."""
        overlap = min(self.bottom, other.bottom) - max(self.top, other.top)
        return max(0.0, overlap) / max(1e-9, min(self.height, other.height))


def _box(polygon: Polygon, width: float, height: float, angle_deg: float) -> Box:
    """Bounding box in % of page size after undoing the page skew.

    DI's `angle` is the content rotation, clockwise-positive, in a y-down frame. Rotating
    points by -angle around the page centre straightens the text lines.
    """
    theta = math.radians(-angle_deg)
    cos, sin = math.cos(theta), math.sin(theta)
    cx, cy = width / 2, height / 2
    xs, ys = [], []
    for x, y in zip(polygon[0::2], polygon[1::2], strict=True):
        dx, dy = x - cx, y - cy
        xs.append(cx + dx * cos - dy * sin)
        ys.append(cy + dx * sin + dy * cos)
    return Box(min(xs) / width * 100, min(ys) / height * 100, max(xs) / width * 100, max(ys) / height * 100)


@dataclass(frozen=True)
class _Item:
    text: str
    box: Box
    is_mark: bool = False
    selected: bool = False
    confidence: float = 1.0


@dataclass(frozen=True)
class CheckboxLabel:
    selected: bool
    label: str
    confidence: float
    row_text: str  # the whole visual row, for context (e.g. the "מקום התאונה:" question)
    ambiguity: str | None = None  # why this pairing must not be trusted; None = reliable

    @property
    def reliable(self) -> bool:
        return self.ambiguity is None


def line_boxes(ocr: OcrResult, page: int = 1) -> list[tuple[str, Box]]:
    """(text, de-skewed box in % of page) for every OCR line on a page."""
    if page not in ocr.page_sizes:
        return []
    width, height = ocr.page_sizes[page]
    angle = ocr.page_angles.get(page, 0.0)
    return [(ln.text, _box(ln.polygon, width, height, angle)) for ln in ocr.lines if ln.page == page]


def _page_items(ocr: OcrResult, page: int) -> list[_Item]:
    width, height = ocr.page_sizes[page]
    angle = ocr.page_angles.get(page, 0.0)
    items = [_Item(ln.text, _box(ln.polygon, width, height, angle)) for ln in ocr.lines if ln.page == page]
    items += [
        _Item("☒" if m.selected else "☐", _box(m.polygon, width, height, angle), True, m.selected, m.confidence)
        for m in ocr.selection_marks if m.page == page
    ]
    return items


def _group_rows(items: list[_Item]) -> list[list[_Item]]:
    """Greedy row clustering on vertical centre; tolerance scales with typical line height."""
    if not items:
        return []
    tolerance = 0.6 * median(i.box.height for i in items)
    rows: list[list[_Item]] = []
    for item in sorted(items, key=lambda i: i.box.y_center):
        if rows and abs(item.box.y_center - rows[-1][0].box.y_center) <= tolerance:
            rows[-1].append(item)
        else:
            rows.append([item])
    return [sorted(row, key=lambda i: -i.box.right) for row in rows]  # right-to-left


def layout_rows(ocr: OcrResult, page: int = 1) -> str:
    """One line per visual row: `y=<top%> | [x <left>-<right>] text | ...` (right-to-left)."""
    if page not in ocr.page_sizes:
        return ""
    out = []
    for row in _group_rows(_page_items(ocr, page)):
        cells = " | ".join(f"[x {i.box.left:.0f}-{i.box.right:.0f}] {i.text}" for i in row)
        out.append(f"y={row[0].box.top:.1f} | {cells}")
    return "\n".join(out)


def _pair(mark: _Item, texts: list[_Item]) -> tuple[str, str | None]:
    """(label, ambiguity reason) for one box."""
    candidates = sorted(
        (
            (mark.box.left - t.box.right, t)
            for t in texts
            if t.box.vertical_overlap(mark.box) >= MIN_VERTICAL_OVERLAP
            and t.box.right <= mark.box.left + LABEL_OVERLAP_TOLERANCE
            and mark.box.left - t.box.right <= MAX_LABEL_GAP
        ),
        key=lambda c: c[0],
    )
    if not candidates:
        return "", "no label within distance threshold"
    best_gap, best = candidates[0]
    if len(candidates) > 1 and candidates[1][0] - best_gap < AMBIGUITY_MARGIN and candidates[1][1].text != best.text:
        return best.text, f"two labels equally close ('{best.text}', '{candidates[1][1].text}')"
    if mark.confidence < MIN_MARK_CONFIDENCE:
        return best.text, f"low selection-mark confidence ({mark.confidence:.2f})"
    return best.text, None


def checkbox_labels(ocr: OcrResult, page: int = 1) -> list[CheckboxLabel]:
    if page not in ocr.page_sizes:
        return []
    items = _page_items(ocr, page)
    texts = [i for i in items if not i.is_mark]
    rows = _group_rows(items)
    results = []
    for mark in (i for i in items if i.is_mark):
        label, ambiguity = _pair(mark, texts)
        row = next(r for r in rows if mark in r)
        results.append(CheckboxLabel(mark.selected, label, mark.confidence, "  ".join(i.text for i in row), ambiguity))
    return results


def checkbox_summary(ocr: OcrResult, page: int = 1) -> str:
    """Prompt-ready list, e.g. `- ☒ SELECTED: "במפעל"   (row: מקום התאונה: ☒ במפעל ...)`."""
    lines = []
    for cb in checkbox_labels(ocr, page):
        mark = "☒ SELECTED" if cb.selected else "☐ not selected"
        label = f'"{cb.label}"' if cb.label else "(no label found)"
        caveat = f"   [UNCERTAIN: {cb.ambiguity}]" if cb.ambiguity else ""
        lines.append(f"- {mark}: {label}{caveat}   (row: {cb.row_text})")
    return "\n".join(lines)
