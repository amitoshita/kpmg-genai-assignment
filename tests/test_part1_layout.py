"""Checkbox -> label pairing on real Document Intelligence output for the three sample forms."""

from part1.layout import checkbox_labels, layout_rows
from part1.postprocess import CHECKBOX_GROUPS, checkbox_value
from tests.conftest import load_ocr

EXPECTED = {
    # sample: (gender, accident location, health fund in section 5)
    "ex1": ("זכר", "במפעל", "מאוחדת"),
    "ex2": ("זכר", "במפעל", "כללית"),
    "ex3": ("זכר", "במפעל", ""),  # only the generic "member" box is ticked
}


def test_every_checkbox_gets_a_label(sample_ocr):
    _, ocr = sample_ocr
    labels = checkbox_labels(ocr)
    assert len(labels) == 14
    assert all(cb.label for cb in labels)


def test_checkbox_groups_resolve_to_expected_values(sample_ocr):
    name, ocr = sample_ocr
    labels = checkbox_labels(ocr)
    gender, location, fund = (
        checkbox_value(CHECKBOX_GROUPS[path], labels)[0]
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
