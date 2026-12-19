"""Geometry-based views of the OCR result, built for the extraction prompt.

DI's markdown reading order is unreliable on this form: labels and values drift apart
(e.g. "תאריך לידה" lands next to the ID digits) and a checkbox glyph sometimes precedes,
sometimes follows its label. Two deterministic views fix that:

* `layout_rows`  - every line and checkbox grouped into visual rows, ordered top-to-bottom
                   and right-to-left (Hebrew reading order), with x-ranges as % of page width
                   so the LLM can align a value under its label.
* `checkbox_labels` - each selection mark paired with its label. On form 283 the box sits
                   immediately to the RIGHT of its label, so the label is the nearest line on
                   the same row whose right edge is at or left of the box.
"""

from dataclasses import dataclass
from statistics import median

from part1.ocr import OcrResult, Polygon

# A label may slightly overlap its box; allow this much overlap (as % of page width).
_LABEL_OVERLAP_TOLERANCE = 1.0
# A box further than this from any label on its row is reported without one.
_MAX_LABEL_GAP = 20.0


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


def _box(polygon: Polygon, width: float, height: float) -> Box:
    """Bounding box in percent of page size, so PDFs (inches) and images (pixels) compare alike."""
    xs, ys = polygon[0::2], polygon[1::2]
    return Box(min(xs) / width * 100, min(ys) / height * 100, max(xs) / width * 100, max(ys) / height * 100)


@dataclass(frozen=True)
class _Item:
    text: str
    box: Box
    is_mark: bool = False


@dataclass(frozen=True)
class CheckboxLabel:
    selected: bool
    label: str
    confidence: float
    row_text: str  # the whole visual row, for context (e.g. the "מקום התאונה:" question)


def _page_items(ocr: OcrResult, page: int) -> list[_Item]:
    width, height = ocr.page_sizes[page]
    items = [_Item(ln.text, _box(ln.polygon, width, height)) for ln in ocr.lines if ln.page == page]
    items += [
        _Item("☒" if m.selected else "☐", _box(m.polygon, width, height), is_mark=True)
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


def _row_text(row: list[_Item]) -> str:
    return "  ".join(i.text for i in row)


def layout_rows(ocr: OcrResult, page: int = 1) -> str:
    """One line per visual row: `y=<top%> | [x <left>-<right>] text | ...` (right-to-left)."""
    if page not in ocr.page_sizes:
        return ""
    out = []
    for row in _group_rows(_page_items(ocr, page)):
        cells = " | ".join(f"[x {i.box.left:.0f}-{i.box.right:.0f}] {i.text}" for i in row)
        out.append(f"y={row[0].box.top:.1f} | {cells}")
    return "\n".join(out)


def checkbox_labels(ocr: OcrResult, page: int = 1) -> list[CheckboxLabel]:
    if page not in ocr.page_sizes:
        return []
    width, height = ocr.page_sizes[page]
    marks = [m for m in ocr.selection_marks if m.page == page]
    rows = _group_rows(_page_items(ocr, page))
    results = []
    for mark in marks:
        mbox = _box(mark.polygon, width, height)
        row = next(r for r in rows if any(i.is_mark and i.box == mbox for i in r))
        candidates = [
            i for i in row
            if not i.is_mark
            and i.box.right <= mbox.left + _LABEL_OVERLAP_TOLERANCE
            and mbox.left - i.box.right <= _MAX_LABEL_GAP
        ]
        label = max(candidates, key=lambda i: i.box.right).text if candidates else ""
        results.append(CheckboxLabel(mark.selected, label, mark.confidence, _row_text(row)))
    return results


def checkbox_summary(ocr: OcrResult, page: int = 1) -> str:
    """Prompt-ready list, grouped by row, e.g. `[☒] במפעל   (row: מקום התאונה: ☒ במפעל ...)`."""
    lines = []
    for cb in checkbox_labels(ocr, page):
        mark = "☒ SELECTED" if cb.selected else "☐ not selected"
        lines.append(f"- {mark}: \"{cb.label or '(no label found)'}\"   (row: {cb.row_text})")
    return "\n".join(lines)
