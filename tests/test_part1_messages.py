"""Hebrew rendering of validation findings (part1/messages.py)."""

import json
import re
from datetime import date
from pathlib import Path

from part1.messages import CORRECTIONS_HE, MESSAGES_HE, localize
from part1.postprocess import REASONS, Note, postprocess
from part1.schema import Form283
from part1.validation import validate
from shared.text import contains_hebrew
from tests.conftest import load_ocr

ROOT = Path(__file__).resolve().parent.parent
GT = ROOT / "part1" / "eval" / "ground_truth"
TODAY = date(2026, 12, 19)


def _issues(name: str, **kwargs) -> list[dict]:
    data = json.loads((GT / f"283_{name}.json").read_text(encoding="utf-8"))
    return validate(data, today=TODAY, **kwargs).to_dict()["issues"]


def test_every_code_in_the_code_has_a_hebrew_template():
    source = (ROOT / "part1" / "validation.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'Issue\(\s*"(?:error|warning|info)",\s*[^,]+,\s*"([a-z_0-9]+)"', source))
    codes |= {"checkbox_fallback", "checkbox_multiple"}  # emitted via the note kind
    assert len(codes) >= 20
    assert codes <= set(MESSAGES_HE), codes - set(MESSAGES_HE)
    assert set(REASONS) == set(CORRECTIONS_HE)


def test_real_findings_render_in_hebrew_without_placeholders():
    note = Note("mobilePhone", "x", "6502474947", "0502474947", code="printed_zero_misread", params={"digit": "6"})
    disagreement = Note("medicalInstitutionFields.healthFundMember", "x", "הנפגע אינו חבר בקופת חולים", "",
                        "checkbox_disagreement", code="checkbox_disagreement")
    issues = _issues("ex1", notes=[note, disagreement], ocr=load_ocr("ex1"))
    rendered = {i["code"]: localize(i, "he") for i in issues}
    for text in rendered.values():
        assert contains_hebrew(text) and "{" not in text
    assert rendered["date_order"].startswith("תאריך קבלת הטופס בקופה (02/02/1999) מוקדם מ")
    assert rendered["auto_correction"] == (
        "בתיבה הראשונה מודפס 0; ה-OCR קרא אותו כ-'6' (שונה מ-'6502474947' ל-'0502474947')")
    assert "המודל קרא: 'הנפגע אינו חבר בקופת חולים'" in rendered["checkbox_disagreement"]
    assert "'∅'" in rendered["checkbox_disagreement"]  # empty value shown explicitly
    assert {i["field"] for i in issues} >= {"idNumber", "address.postalCode"}  # paths untouched


def test_english_keeps_the_original_message_and_unknown_codes_fall_back():
    issue = _issues("ex2")[0]
    assert localize(issue, "en") == issue["message"]
    unknown = {"code": "something_new", "message": "Plain English", "params": {}}
    assert localize(unknown, "he") == "Plain English"
    missing_param = {"code": "id_length", "message": "9 digits", "params": {}}
    assert localize(missing_param, "he") == "9 digits"


def test_postprocess_notes_carry_codes():
    _, notes = postprocess(Form283.model_validate({**Form283.empty().model_dump(), "mobilePhone": "6502474947",
                                                  "idNumber": "0334521567ס״ב"}))
    assert {(n.field, n.code) for n in notes} >= {("mobilePhone", "printed_zero_misread"), ("idNumber", "non_digits")}
