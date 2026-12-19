"""Checkbox -> label pairing on real Document Intelligence output for the sample forms, incl. skew/scale."""

import copy
import math

import pytest

from part1.layout import checkbox_labels, layout_rows
from part1.ocr import OcrResult
from part1.postprocess import CHECKBOX_GROUPS, checkbox_value
from tests.conftest import load_ocr

EXPECTED = {
    # sample: (gender, accident location, health fund in section 5)
    "ex1": ("זכר", "במפעל", "מאוחדת"),
    "ex2": ("זכר", "במפעל", "כללית"),
    "ex3": ("זכר", "במפעל", ""),  # only the generic "member" box is ticked
}


def test_every_checkbox_gets_a_reliable_label(sample_ocr):
    _, ocr = sample_ocr
    labels = checkbox_labels(ocr)
    assert len(labels) == 14
    assert all(cb.label and cb.reliable for cb in labels)


def test_checkbox_groups_resolve_to_expected_values(sample_ocr):
    name, ocr = sample_ocr
    labels = checkbox_labels(ocr)
    gender, location, fund = (
        checkbox_value(CHECKBOX_GROUPS[path], labels).value
        for path in ("gender", "accidentLocation", "medicalInstitutionFields.healthFundMember")
    )
    assert (gender, location, fund) == EXPECTED[name]


def test_ex3_generic_member_box_is_selected_but_no_fund():
    labels = {cb.label: cb.selected for cb in checkbox_labels(load_ocr("ex3"))}
    assert labels["הנפגע חבר בקופת חולים"] is True
    assert not any(labels[f] for f in ("כללית", "מאוחדת", "מכבי", "לאומית"))


def test_layout_rows_put_header_dates_under_their_labels():
    rows = layout_rows(load_ocr("ex1")).splitlines()
    value_row = next(r for r in rows if "02021999" in r)
    # Right-to-left order within a row: receipt date (under its label) comes before filling date.
    assert value_row.index("02021999") < value_row.index("25012023")
    label_row = next(r for r in rows if "תאריך קבלת הטופס בקופה" in r)
    assert label_row.index("תאריך קבלת הטופס בקופה") < label_row.index("תאריך מילוי הטופס")


# --- Robustness: skew and scale -------------------------------------------------------

GROUP_PATHS = ("gender", "accidentLocation", "medicalInstitutionFields.healthFundMember")


def _transform(ocr: OcrResult, angle_deg: float, scale: float, report_angle: bool) -> OcrResult:
    """Rotate page content clockwise by angle (y-down frame) and scale it, like a skewed scan at another DPI."""
    out = copy.deepcopy(ocr)
    width, height = ocr.page_sizes[1]
    theta = math.radians(angle_deg)
    cos, sin = math.cos(theta), math.sin(theta)

    def move(poly):
        pts = []
        for x, y in zip(poly[0::2], poly[1::2], strict=True):
            dx, dy = x - width / 2, y - height / 2
            pts += [(width / 2 + dx * cos - dy * sin) * scale, (height / 2 + dx * sin + dy * cos) * scale]
        return pts

    for coll in (out.lines, out.words, out.selection_marks):
        for i, item in enumerate(coll):
            coll[i] = type(item)(**{**item.__dict__, "polygon": move(item.polygon)})
    out.page_sizes = {1: (width * scale, height * scale)}
    out.page_angles = {1: angle_deg if report_angle else 0.0}
    return out


@pytest.mark.parametrize("name", ["ex1", "ex2", "ex3"])
@pytest.mark.parametrize("angle", [-5.0, -2.0, 2.0, 5.0])
def test_skew_with_detected_angle_gives_same_decisions(name, angle):
    ocr = _transform(load_ocr(name), angle, scale=150, report_angle=True)  # inches -> 150 DPI pixels
    labels = checkbox_labels(ocr)
    assert tuple(checkbox_value(CHECKBOX_GROUPS[p], labels).value for p in GROUP_PATHS) == EXPECTED[name]


@pytest.mark.parametrize("name", ["ex1", "ex2", "ex3"])
@pytest.mark.parametrize("angle", [-6.0, -3.0, -1.0, 1.0, 3.0, 6.0])
def test_skew_without_angle_never_yields_a_wrong_value(name, angle):
    """If DI did not report the skew, the pairing may refuse to decide, but must never be wrong."""
    labels = checkbox_labels(_transform(load_ocr(name), angle, scale=1.0, report_angle=False))
    for path, expected in zip(GROUP_PATHS, EXPECTED[name], strict=True):
        assert checkbox_value(CHECKBOX_GROUPS[path], labels).value in (expected, None)


def test_real_rotated_scan_fixture():
    """ex1 rendered at 200 DPI and rotated 2° (see part1/eval/variants.py), real DI output."""
    labels = checkbox_labels(load_ocr("ex1_jpg200_rot2"))
    assert all(cb.reliable for cb in labels)
    assert tuple(checkbox_value(CHECKBOX_GROUPS[p], labels).value for p in GROUP_PATHS) == EXPECTED["ex1"]
