import pytest

from part1.layout import CheckboxLabel
from part1.postprocess import normalize_phone, postprocess
from part1.schema import Form283


def _form(**overrides) -> Form283:
    data = Form283.empty().model_dump()
    for path, value in overrides.items():
        if "__" in path:
            outer, inner = path.split("__")
            data[outer][inner] = value
        else:
            data[path] = value
    return Form283.model_validate(data)


# --- ID: kept exactly as written (user decision; see README) ---------------------------


@pytest.mark.parametrize("raw", ["8775245631", "0334521567", "022456120"])  # real sample IDs
def test_id_digits_are_kept_exactly_as_read(raw):
    form, notes = postprocess(_form(idNumber=raw))
    assert form.idNumber == raw
    assert not any(n.field == "idNumber" for n in notes)


def test_id_separators_removed_but_never_truncated():
    form, notes = postprocess(_form(idNumber="0334521567ס״ב"))
    assert form.idNumber == "0334521567"
    assert [n.field for n in notes] == ["idNumber"]


# --- Phones: printed leading 0 ---------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected", "changed"),
    [
        ("6502474947", "0502474947", True),   # ex1 mobile: printed 0 read as 6
        ("8975423541", "0975423541", True),   # ex3 landline: printed 0 read as 8
        ("097656054", "097656054", False),    # ex2 landline: read correctly
        ("502474947", "0502474947", True),    # printed 0 not captured at all
        ("ח", "", True),                       # empty box: stray glyph only
        ("0", "", True),                       # only the printed 0
        ("", "", False),
        ("050-247-4947", "0502474947", False),  # separators only
    ],
)
def test_normalize_phone(raw, expected, changed):
    value, reason = normalize_phone(raw)
    assert value == expected
    assert (reason is not None) == changed


def test_phone_corrections_are_recorded_as_notes():
    form, notes = postprocess(_form(mobilePhone="6502474947"))
    assert form.mobilePhone == "0502474947"
    assert notes[0].field == "mobilePhone" and notes[0].before == "6502474947"


# --- Dates ----------------------------------------------------------------------------


def test_single_digit_day_and_month_zero_padded_year_untouched():
    form, _ = postprocess(_form(dateOfInjury__day="5", dateOfInjury__month="4", dateOfInjury__year="2022"))
    assert form.dateOfInjury.model_dump() == {"day": "05", "month": "04", "year": "2022"}


def test_inconsistent_dates_are_not_fixed():
    # ex1: receipt 1999 < injury 2022. Postprocessing must leave it for validation to flag.
    form, _ = postprocess(_form(formReceiptDateAtClinic__year="1999", dateOfInjury__year="2022"))
    assert form.formReceiptDateAtClinic.year == "1999"


# --- Checkbox groups ------------------------------------------------------------------


def _cb(label: str, selected: bool) -> CheckboxLabel:
    return CheckboxLabel(selected=selected, label=label, confidence=0.99, row_text="")


FUND_BOXES_MEMBER_ONLY = [
    _cb("הנפגע חבר בקופת חולים", True), _cb("כללית", False), _cb("מאוחדת", False),
    _cb("מכבי", False), _cb("לאומית", False), _cb("הנפגע אינו חבר בקופת חולים", False),
]


def test_checkbox_geometry_overrides_model_and_records_note():
    form, notes = postprocess(
        _form(medicalInstitutionFields__healthFundMember="הנפגע אינו חבר בקופת חולים"), FUND_BOXES_MEMBER_ONLY,
    )
    assert form.medicalInstitutionFields.healthFundMember == ""
    assert notes[0].field == "medicalInstitutionFields.healthFundMember"


def test_model_value_kept_when_no_boxes_detected():
    form, notes = postprocess(_form(gender="נקבה"), checkboxes=[])
    assert form.gender == "נקבה" and notes == []


def test_other_location_keeps_free_text():
    boxes = [_cb("במפעל", False), _cb("אחר", True)]
    form, notes = postprocess(_form(accidentLocation="מחסן של לקוח"), boxes)
    assert form.accidentLocation == "מחסן של לקוח" and notes == []


def test_label_matching_tolerates_ocr_spacing():
    boxes = [_cb("ת.דרכים בעבודה", True), _cb("במפעל", False)]
    form, _ = postprocess(_form(accidentLocation=""), boxes)
    assert form.accidentLocation == "ת. דרכים בעבודה"


def test_two_ticks_in_a_group_keeps_model_value_and_flags_it():
    boxes = [_cb("זכר", True), _cb("נקבה", True)]
    form, notes = postprocess(_form(gender="זכר"), boxes)
    assert form.gender == "זכר"
    assert "2 boxes ticked" in notes[0].message
