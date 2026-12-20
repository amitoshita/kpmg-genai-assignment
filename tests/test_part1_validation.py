import json
from datetime import date
from pathlib import Path

import pytest

from part1.postprocess import Note
from part1.schema import Form283
from part1.validation import validate
from shared.israeli import id_checksum_ok
from tests.conftest import load_ocr

GT_DIR = Path(__file__).resolve().parent.parent / "part1" / "eval" / "ground_truth"
TODAY = date(2026, 12, 19)


def _gt(name: str) -> dict:
    return json.loads((GT_DIR / f"283_{name}.json").read_text(encoding="utf-8"))


def _codes(report, field=None) -> set[str]:
    return {i.code for i in report.issues if field is None or i.field == field}


# --- Israeli ID checksum on the real sample IDs (none of them pass) ---------------------


@pytest.mark.parametrize("raw", ["022456120", "877524563", "775245631", "033452156", "334521567"])
def test_sample_ids_and_their_9_digit_windows_fail_checksum(raw):
    assert not id_checksum_ok(raw)


@pytest.mark.parametrize("valid", ["000000018", "123456782"])
def test_checksum_accepts_valid_ids(valid):
    assert id_checksum_ok(valid)


def test_id_warnings_never_errors():
    ten = validate(_gt("ex1"), today=TODAY)  # 8775245631
    assert "id_10_digits" in _codes(ten, "idNumber")
    nine = validate(_gt("ex2"), today=TODAY)  # 022456120 fails checksum
    assert "id_checksum" in _codes(nine, "idNumber")
    assert not [i for i in ten.issues + nine.issues if i.field == "idNumber" and i.level == "error"]


# --- Schema ---------------------------------------------------------------------------


def test_schema_violation_is_reported_not_raised():
    bad = _gt("ex1")
    del bad["address"]["poBox"]
    bad["extra"] = "x"
    report = validate(bad, today=TODAY)
    assert not report.schema_valid and report.status == "errors"
    assert {i.field for i in report.issues} >= {"address.poBox", "extra"}


# --- The known data-quality findings on the samples --------------------------------------


def test_ex1_findings():
    report = validate(_gt("ex1"), today=TODAY)
    assert report.schema_valid and not report.errors
    assert _codes(report, "formReceiptDateAtClinic") == {"date_order"}
    assert "postal_code_format" in _codes(report, "address.postalCode")
    assert report.status == "needs review"


def test_ex3_normal_date_order_not_flagged():
    report = validate(_gt("ex3"), today=TODAY)  # filling 20/05/1999 <= receipt 30/06/1999
    assert "date_order" not in _codes(report)
    assert "landline_format" in _codes(report, "landlinePhone")  # 10-digit 09 number


# --- Formats and cross-field ------------------------------------------------------------


def _with(**kw) -> dict:
    data = _gt("ex2")
    for path, value in kw.items():
        outer, _, inner = path.partition("__")
        if inner:
            data[outer][inner] = value
        else:
            data[outer] = value
    return data


@pytest.mark.parametrize(
    ("overrides", "field", "code", "level"),
    [
        ({"dateOfBirth__day": "31", "dateOfBirth__month": "02"}, "dateOfBirth", "date_invalid", "error"),
        ({"dateOfBirth__day": ""}, "dateOfBirth", "date_partial", "warning"),
        ({"timeOfInjury": "25:99"}, "timeOfInjury", "time_format", "error"),
        ({"mobilePhone": "0754412742"}, "mobilePhone", "mobile_format", "warning"),
        ({"idNumber": "02245612O"}, "idNumber", "id_not_digits", "error"),
        ({"dateOfBirth__year": "1996"}, "dateOfBirth", "age_implausible", "warning"),  # age 8 at injury
        ({"dateOfBirth__year": "2010"}, "dateOfInjury", "date_order", "warning"),  # born after the injury
        ({"dateOfInjury__year": "2030"}, "dateOfInjury", "date_future", "warning"),
        ({"signature": "חתימה X"}, "signature", "signature_is_label", "warning"),
        ({"signature": "הלוי שלמה"}, "signature", "signature_is_applicant_name", "warning"),
    ],
)
def test_rules(overrides, field, code, level):
    report = validate(_with(**overrides), today=TODAY)
    assert any(i.field == field and i.code == code and i.level == level for i in report.issues)


def test_signature_with_first_name_only_is_fine():
    assert "signature_is_applicant_name" not in _codes(validate(_gt("ex3"), today=TODAY))


# --- Completeness ---------------------------------------------------------------------


def test_completeness_scores():
    report = validate(_gt("ex2"), today=TODAY)
    assert report.completeness["key_fields"] == 100.0
    assert report.completeness["medical_institution_section"] == pytest.approx(33.3)
    assert "address.entrance" in report.empty_fields
    empty = validate(Form283.empty(), today=TODAY)
    assert empty.completeness["overall"] == 0.0


# --- OCR-backed checks ----------------------------------------------------------------


def test_ocr_confidence_located_for_ground_truth_values():
    report = validate(_gt("ex1"), ocr=load_ocr("ex1"), today=TODAY)
    assert report.field_confidence["lastName"] > 0.9
    assert report.field_confidence["dateOfInjury.day"] is not None
    assert "value_not_in_ocr" not in _codes(report)


def test_reordered_date_digits_are_flagged():
    """gpt-4o-mini's real mistake on ex1: birth date 02/02/1995 read as 20/02/1995."""
    data = _gt("ex1")
    data["dateOfBirth"]["day"] = "20"
    report = validate(data, ocr=load_ocr("ex1"), today=TODAY)
    assert "value_not_in_ocr" in _codes(report, "dateOfBirth")


def test_boxed_vs_written_injury_date_mismatch():
    report = validate(_with(dateOfInjury__day="13"), ocr=load_ocr("ex2"), today=TODAY)
    assert "injury_date_mismatch" in _codes(report, "dateOfInjury")


def test_checkbox_disagreement_shows_both_values():
    note = Note("medicalInstitutionFields.healthFundMember", "x", "הנפגע אינו חבר בקופת חולים", "",
                "checkbox_disagreement")
    report = validate(_gt("ex3"), notes=[note], today=TODAY)
    issue = next(i for i in report.issues if i.code == "checkbox_disagreement")
    assert issue.level == "warning" and "הנפגע אינו חבר בקופת חולים" in issue.message


def test_corrections_are_info_not_warnings():
    note = Note("mobilePhone", "printed 0", "6502474947", "0502474947")
    report = validate(_gt("ex1"), notes=[note], today=TODAY)
    assert next(i for i in report.issues if i.field == "mobilePhone" and i.code == "auto_correction").level == "info"


def test_swapped_header_dates_are_flagged_from_layout():
    """gpt-4o-mini once swapped ex2's side-by-side header dates; the layout shows which label each sits under."""
    data = _gt("ex2")
    data["formFillingDate"], data["formReceiptDateAtClinic"] = data["formReceiptDateAtClinic"], data["formFillingDate"]
    report = validate(data, ocr=load_ocr("ex2"), today=TODAY)
    flagged = {i.field for i in report.issues if i.code == "date_under_other_label"}
    assert flagged == {"formFillingDate", "formReceiptDateAtClinic"}


def test_correct_header_dates_not_flagged():
    for name in ("ex1", "ex2", "ex3"):
        report = validate(_gt(name), ocr=load_ocr(name), today=TODAY)
        assert "date_under_other_label" not in _codes(report)
