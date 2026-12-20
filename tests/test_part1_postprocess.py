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
    assert [n.field for n in notes if n.kind == "correction"] == ["idNumber"]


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
        ("1134567890", "1134567890", False),  # "0134567890" is not a plausible phone: left alone
        ("148123456", "048123456", True),     # English sample: 9-digit landline, printed 0 read as 1
        ("6012345678", "6012345678", False),  # "0012345678" is implausible: left alone
    ],
)
def test_normalize_phone(raw, expected, changed):
    value, reason = normalize_phone(raw)
    assert value == expected
    assert (reason is not None) == changed


def test_phone_corrections_are_recorded_as_notes():
    form, notes = postprocess(_form(mobilePhone="6502474947"))
    assert form.mobilePhone == "0502474947"
    note = next(n for n in notes if n.field == "mobilePhone")
    assert note.before == "6502474947" and note.kind == "correction"


# --- Dates ----------------------------------------------------------------------------


def test_single_digit_day_and_month_zero_padded_year_untouched():
    form, _ = postprocess(_form(dateOfInjury__day="5", dateOfInjury__month="4", dateOfInjury__year="2022"))
    assert form.dateOfInjury.model_dump() == {"day": "05", "month": "04", "year": "2022"}


def test_inconsistent_dates_are_not_fixed():
    # ex1: receipt 1999 < injury 2022. Postprocessing must leave it for validation to flag.
    form, _ = postprocess(_form(formReceiptDateAtClinic__year="1999", dateOfInjury__year="2022"))
    assert form.formReceiptDateAtClinic.year == "1999"


# --- Checkbox groups ------------------------------------------------------------------


def _cb(label: str, selected: bool, ambiguity: str | None = None, row: str = "") -> CheckboxLabel:
    return CheckboxLabel(selected=selected, label=label, confidence=0.99, row_text=row, ambiguity=ambiguity)


FUNDS = ("כללית", "מאוחדת", "מכבי", "לאומית", "הנפגע אינו חבר בקופת חולים")
LOCATIONS = ("במפעל", "ת. דרכים בעבודה", "ת. דרכים בדרך לעבודה/מהעבודה", "תאונה בדרך ללא רכב", "אחר")


def _group(options, ticked=(), **overrides) -> list[CheckboxLabel]:
    return [overrides.get(o, _cb(o, o in ticked)) for o in options]


def _by_kind(notes, kind):
    return [n for n in notes if n.kind == kind]


def test_disagreement_keeps_pairing_and_records_both_values():
    boxes = [_cb("הנפגע חבר בקופת חולים", True), *_group(FUNDS)]
    form, notes = postprocess(_form(medicalInstitutionFields__healthFundMember="הנפגע אינו חבר בקופת חולים"), boxes)
    assert form.medicalInstitutionFields.healthFundMember == ""
    [note] = _by_kind(notes, "checkbox_disagreement")
    assert (note.before, note.after) == ("הנפגע אינו חבר בקופת חולים", "")


def test_agreement_produces_no_checkbox_note():
    form, notes = postprocess(_form(gender="זכר"), _group(("זכר", "נקבה"), ticked=("זכר",)))
    assert form.gender == "זכר"
    assert not [n for n in notes if n.field == "gender"]


def test_model_value_kept_when_no_boxes_detected():
    form, notes = postprocess(_form(gender="נקבה"), checkboxes=[])
    assert form.gender == "נקבה"
    assert {n.field for n in _by_kind(notes, "checkbox_fallback")} == {
        "gender", "accidentLocation", "medicalInstitutionFields.healthFundMember"}


def test_ambiguous_pairing_falls_back_to_model():
    boxes = _group(("זכר", "נקבה"), ticked=("זכר",), **{"זכר": _cb("זכר", True, "two labels equally close")})
    form, notes = postprocess(_form(gender="נקבה"), boxes)
    assert form.gender == "נקבה"
    assert "two labels equally close" in next(n for n in notes if n.field == "gender").message


def test_missing_option_falls_back_instead_of_forcing_empty():
    # The rotated-scan failure mode: the ticked box lost its label, the others look unticked.
    boxes = [_cb(o, False) for o in FUNDS if o != "מאוחדת"]
    form, notes = postprocess(_form(medicalInstitutionFields__healthFundMember="מאוחדת"), boxes)
    assert form.medicalInstitutionFields.healthFundMember == "מאוחדת"
    note = next(n for n in notes if n.field == "medicalInstitutionFields.healthFundMember")
    assert note.kind == "checkbox_fallback" and "option not found: מאוחדת" in note.message


def test_unlabeled_box_in_group_row_falls_back():
    boxes = [*_group(("זכר", "נקבה")), _cb("", True, "no label within distance threshold", row="☒ זכר ☐ נקבה")]
    form, _ = postprocess(_form(gender="זכר"), boxes)
    assert form.gender == "זכר"


def test_other_location_keeps_free_text():
    form, notes = postprocess(_form(accidentLocation="מחסן של לקוח"), _group(LOCATIONS, ticked=("אחר",)))
    assert form.accidentLocation == "מחסן של לקוח"
    assert not [n for n in notes if n.field == "accidentLocation"]


def test_label_matching_tolerates_ocr_spacing():
    boxes = _group(LOCATIONS, ticked=("ת. דרכים בעבודה",), **{"ת. דרכים בעבודה": _cb("ת.דרכים בעבודה", True)})
    form, _ = postprocess(_form(accidentLocation=""), boxes)
    assert form.accidentLocation == "ת. דרכים בעבודה"


def test_two_ticks_in_a_group_keeps_model_value_and_flags_it():
    form, notes = postprocess(_form(gender="זכר"), _group(("זכר", "נקבה"), ticked=("זכר", "נקבה")))
    assert form.gender == "זכר"
    assert _by_kind(notes, "checkbox_multiple")[0].field == "gender"


@pytest.mark.parametrize(
    ("raw", "kind", "expected"),
    [
        ("541234567", "mobile", "0541234567"),   # printed 0 missing: prepend (replacing would give 041...)
        ("1541234567", "mobile", "0541234567"),  # printed 0 misread as 1
        ("6502474947", "mobile", "0502474947"),  # ex1
        ("148123456", "any", "048123456"),       # English sample landline
        ("8975423541", "any", "0975423541"),     # ex3 landline (10 digits, kept as written after the fix)
    ],
)
def test_phone_fix_tries_misread_then_missing_zero_per_field_kind(raw, kind, expected):
    assert normalize_phone(raw, kind)[0] == expected
