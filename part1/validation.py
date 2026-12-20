"""Validation report for an extracted form 283: accuracy signals and completeness without ground truth.

Levels:
* error   - the value cannot be right as stored (e.g. 31/02, a non-digit ID, "25:99").
* warning - plausible but needs human review (checksum fails, dates out of order, low OCR
            confidence, model unsure, checkbox pairing and model disagree...).
* info    - an automatic correction that was applied (listed so nothing is silent).

Nothing here changes the data. It reports on what was extracted, as written.
"""

import dataclasses
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import ValidationError

from part1.layout import line_boxes
from part1.ocr import OcrResult
from part1.postprocess import Note
from part1.schema import Form283, leaf_paths
from shared.israeli import LANDLINE_RE, MOBILE_RE, POSTAL_CODE_RE, id_checksum_ok
from shared.text import normalize_he

Level = Literal["error", "warning", "info"]
LOW_OCR_CONFIDENCE = 0.80
DATE_FIELDS = ("dateOfBirth", "dateOfInjury", "formFillingDate", "formReceiptDateAtClinic")
DATE_LABELS = {
    "dateOfBirth": "birth date", "dateOfInjury": "injury date",
    "formFillingDate": "form filling date", "formReceiptDateAtClinic": "clinic receipt date",
}
MEDICAL_SECTION = "medicalInstitutionFields."
# Fields the form's own instructions call out as essential (page 2): personal details, injury
# date and time, and the health fund.
KEY_FIELDS = (
    "lastName", "firstName", "idNumber", "gender", "dateOfBirth.day", "dateOfBirth.month", "dateOfBirth.year",
    "dateOfInjury.day", "dateOfInjury.month", "dateOfInjury.year", "timeOfInjury", "accidentDescription",
)
# Values that must appear digit-for-digit in the OCR text; if they don't, the model probably
# did not read them from the page (e.g. reordered date digits).
_VERBATIM_FIELDS = ("idNumber", "landlinePhone", "mobilePhone", "address.postalCode", *DATE_FIELDS)
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")
_FREE_TEXT_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?!\d)")


@dataclass(frozen=True)
class Issue:
    level: Level
    field: str
    code: str
    message: str  # English; part1.messages.localize renders it in the UI language from code + params
    params: dict[str, Any] = dataclasses.field(default_factory=dict, hash=False, compare=False)


@dataclass
class ValidationReport:
    schema_valid: bool
    issues: list[Issue] = field(default_factory=list)
    completeness: dict[str, float] = field(default_factory=dict)
    field_confidence: dict[str, float | None] = field(default_factory=dict)  # None = value not located in OCR
    empty_fields: list[str] = field(default_factory=list)
    # None = not checked (no OCR given); otherwise {"is_form_283": bool, "markers_found": [...]}
    form_type: dict[str, Any] | None = None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def status(self) -> str:
        if self.form_type is not None and not self.form_type["is_form_283"]:
            return "not form 283"  # most important signal: the output is probably meaningless
        if not self.schema_valid or self.errors:
            return "errors"
        return "needs review" if self.warnings else "ok"

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["status"] = self.status
        return out


# --- individual checks -----------------------------------------------------------------


def _parse_date(parts: dict[str, str]) -> date | None:
    try:
        return date(int(parts["year"]), int(parts["month"]), int(parts["day"]))
    except (ValueError, KeyError):
        return None


def _check_schema(raw: dict[str, Any]) -> tuple[Form283 | None, list[Issue]]:
    try:
        return Form283.model_validate(raw), []
    except ValidationError as exc:
        return None, [
            Issue("error", ".".join(str(p) for p in err["loc"]), "schema", err["msg"], {"msg": err["msg"]})
            for err in exc.errors()
        ]


def _check_id(value: str) -> list[Issue]:
    if not value:
        return []
    if not value.isdigit():
        return [Issue("error", "idNumber", "id_not_digits", "ID must contain digits only")]
    if len(value) == 10:
        return [Issue("warning", "idNumber", "id_10_digits",
                      "10 digits read, expected 9; check-digit box may have been merged. Kept as written.")]
    if len(value) != 9:
        return [Issue("warning", "idNumber", "id_length", f"{len(value)} digits read, expected 9", {"n": len(value)})]
    if not id_checksum_ok(value):
        return [Issue("warning", "idNumber", "id_checksum",
                      "Fails the Israeli ID check digit; verify against the form")]
    return []


def _check_formats(form: Form283) -> list[Issue]:
    issues = _check_id(form.idNumber)
    if form.mobilePhone and not MOBILE_RE.match(form.mobilePhone):
        issues.append(Issue("warning", "mobilePhone", "mobile_format",
                            f"'{form.mobilePhone}' is not an Israeli mobile number (05X + 7 digits)",
                            {"value": form.mobilePhone}))
    if form.landlinePhone and not LANDLINE_RE.match(form.landlinePhone):
        issues.append(Issue("warning", "landlinePhone", "landline_format",
                            f"'{form.landlinePhone}' is not a valid Israeli landline (0X + 7 digits, or 07X + 7)",
                            {"value": form.landlinePhone}))
    postal = form.address.postalCode
    if postal and not POSTAL_CODE_RE.match(postal):
        issues.append(Issue("warning", "address.postalCode", "postal_code_format",
                            f"Israeli postal codes have 7 digits; '{postal}' has {len(postal)}",
                            {"value": postal, "n": len(postal)}))
    if form.timeOfInjury and not _TIME_RE.match(form.timeOfInjury.strip()):
        issues.append(Issue("error", "timeOfInjury", "time_format", f"'{form.timeOfInjury}' is not a valid HH:MM time",
                            {"value": form.timeOfInjury}))
    data = form.model_dump()
    for name in DATE_FIELDS:
        parts = data[name]
        filled = [k for k, v in parts.items() if v]
        if not filled:
            continue
        if len(filled) < 3:
            issues.append(Issue("warning", name, "date_partial", f"{DATE_LABELS[name]} is only partially filled",
                                {"date": name}))
        elif _parse_date(parts) is None:
            written = f"{parts['day']}/{parts['month']}/{parts['year']}"
            issues.append(Issue("error", name, "date_invalid", f"{DATE_LABELS[name]} {written} is not a real date",
                                {"date": name, "written": written}))
        elif len(parts["year"]) != 4:
            issues.append(Issue("warning", name, "date_year", f"{DATE_LABELS[name]} year should have 4 digits",
                                {"date": name}))
    return issues


def _check_cross_fields(form: Form283, today: date) -> list[Issue]:
    data = form.model_dump()
    d = {name: _parse_date(data[name]) for name in DATE_FIELDS}
    issues = []

    def order(earlier: str, later: str) -> None:
        if d[earlier] and d[later] and d[earlier] > d[later]:
            issues.append(Issue(
                "warning", later, "date_order",
                f"{DATE_LABELS[later]} ({d[later]:%d/%m/%Y}) is before the {DATE_LABELS[earlier]} "
                f"({d[earlier]:%d/%m/%Y}). Kept as written.",
                {"later": later, "later_date": f"{d[later]:%d/%m/%Y}", "earlier": earlier,
                 "earlier_date": f"{d[earlier]:%d/%m/%Y}"},
            ))

    order("dateOfInjury", "formFillingDate")
    order("formFillingDate", "formReceiptDateAtClinic")
    order("dateOfInjury", "formReceiptDateAtClinic")
    order("dateOfBirth", "dateOfInjury")
    for name, value in d.items():
        if value and value > today:
            issues.append(Issue("warning", name, "date_future", f"{DATE_LABELS[name]} is in the future",
                                {"date": name}))
    if d["dateOfBirth"] and d["dateOfInjury"] and d["dateOfBirth"] < d["dateOfInjury"]:
        age = (d["dateOfInjury"] - d["dateOfBirth"]).days // 365
        if not 14 <= age <= 100:
            issues.append(Issue("warning", "dateOfBirth", "age_implausible",
                                f"Age at injury would be {age}, which is unusual for a self-employed worker",
                                {"age": age}))
    return issues


def _check_signature(form: Form283) -> list[Issue]:
    sig = normalize_he(form.signature)
    if not sig:
        return []
    if "חתימה" in sig:
        return [Issue("warning", "signature", "signature_is_label",
                      "Signature contains the printed label 'חתימה'; likely no signature was written")]
    names = {normalize_he(f"{form.lastName} {form.firstName}"), normalize_he(f"{form.firstName} {form.lastName}")}
    if sig in names - {""}:
        return [Issue("warning", "signature", "signature_is_applicant_name",
                      "Signature equals the applicant name from 'שם המבקש'; verify a signature was written")]
    return []


def _check_verbatim(confidence: dict[str, float | None]) -> list[Issue]:
    issues = []
    for name in _VERBATIM_FIELDS:
        paths = [p for p in confidence if p == name or p.startswith(name + ".")]
        if paths and all(confidence[p] is None for p in paths):
            issues.append(Issue("warning", name, "value_not_in_ocr",
                                "These digits do not appear in the OCR text; the value may be misread or reordered"))
    return issues


def _check_free_text_injury_date(form: Form283, ocr: OcrResult) -> list[Issue]:
    """Section 3 repeats the injury date as free text ("בתאריך 16.04.2022"); compare with the boxes."""
    boxed = _parse_date(form.dateOfInjury.model_dump())
    for line in ocr.lines:
        if line.page != 1:
            continue
        match = _FREE_TEXT_DATE_RE.search(line.text)
        if not match:
            continue
        day, month, year = (int(g) for g in match.groups())
        try:
            written = date(year, month, day)
        except ValueError:
            continue
        if boxed and written != boxed:
            return [Issue("warning", "dateOfInjury", "injury_date_mismatch",
                          f"Boxed injury date {boxed:%d/%m/%Y} differs from the date written in section 3 "
                          f"({written:%d/%m/%Y})", {"boxed": f"{boxed:%d/%m/%Y}", "written": f"{written:%d/%m/%Y}"})]
        return []
    return []


# The output schema defines the target document: National Insurance form 283 (בל/283). These printed
# markers identify it; at least 2 of 3 must be present (tolerates one lost to a poor scan, while page 2
# of the form, which carries only the "בל/283" footer, is still rejected).
FORM_283_MARKERS = {
    "form_number": re.compile(r"בל\s*/\s*283"),
    "title": re.compile("בקשה למתן טיפול רפואי"),
    "injured_self_employed": re.compile("לנפגע עבודה"),
}
FORM_283_MIN_MARKERS = 2


def detect_form_283(ocr: OcrResult) -> dict[str, Any]:
    text = normalize_he(ocr.markdown + "\n" + "\n".join(line.text for line in ocr.lines))
    found = [name for name, pattern in FORM_283_MARKERS.items() if pattern.search(text)]
    return {"is_form_283": len(found) >= FORM_283_MIN_MARKERS, "markers_found": found}


# The two header dates sit side by side under their printed labels; models sometimes swap them.
HEADER_DATE_LABELS = {"formFillingDate": "תאריך מילוי הטופס", "formReceiptDateAtClinic": "תאריך קבלת הטופס בקופה"}


def _check_header_date_positions(form: Form283, ocr: OcrResult) -> list[Issue]:
    """Each header date's digits must sit under its own label (horizontal overlap), not the other one."""
    lines = line_boxes(ocr)
    labels = {name: next((b for t, b in lines if normalize_he(t) == normalize_he(label)), None)
              for name, label in HEADER_DATE_LABELS.items()}
    if None in labels.values():
        return []  # labels not found (e.g. a different scan); nothing to compare against
    data = form.model_dump()
    issues = []
    for name in HEADER_DATE_LABELS:
        digits = "".join(data[name][k] for k in ("day", "month", "year"))
        value_box = next((b for t, b in lines if len(digits) == 8 and t.replace(" ", "") == digits), None)
        if value_box is None:
            continue
        overlap = {f: max(0.0, min(value_box.right, lb.right) - max(value_box.left, lb.left))
                   for f, lb in labels.items()}
        under = max(overlap, key=overlap.get)
        if overlap[under] > 0 and under != name:
            issues.append(Issue(
                "warning", name, "date_under_other_label",
                f"These digits sit under the label '{HEADER_DATE_LABELS[under]}' on the form; the two header "
                "dates may be swapped",
                {"other": under},
            ))
    return issues


def _locate_tokens(path: str, value: str) -> list[str]:
    if path.split(".")[0] in DATE_FIELDS:
        return []  # handled per date block below
    if path in ("landlinePhone", "mobilePhone"):
        return [value[1:]] if len(value) > 1 else []  # first digit may be the restored printed 0
    if path == "idNumber":
        return [value]
    return [t for t in (normalize_he(tok).strip(".,:;") for tok in value.split()) if t]


def _field_confidence(form: Form283, ocr: OcrResult) -> dict[str, float | None]:
    """Min DI word confidence over the words that make up each extracted value."""
    words = [(normalize_he(w.text).strip(".,:;"), w.confidence) for w in ocr.words if w.page == 1]

    def conf_of(token: str) -> float | None:
        hits = [c for text, c in words if text == token or (len(token) >= 3 and len(text) >= 3 and token in text)]
        return min(hits) if hits else None

    out: dict[str, float | None] = {}
    flat = leaf_paths(form.model_dump())
    for path, value in flat.items():
        if not value or path.startswith(MEDICAL_SECTION + "healthFundMember") or path in ("gender", "accidentLocation"):
            continue  # empty, or decided from checkboxes (their confidence is reported separately)
        tokens = _locate_tokens(path, value)
        if path.split(".")[0] in DATE_FIELDS:
            block = form.model_dump()[path.split(".")[0]]
            tokens = [block["day"] + block["month"] + block["year"]]
        confidences = [conf_of(t) for t in tokens]
        out[path] = None if not confidences or None in confidences else min(confidences)  # type: ignore[type-var]
    return out


def _notes_to_issues(notes: list[Note]) -> list[Issue]:
    issues = []
    for n in notes:
        if n.kind == "checkbox_disagreement":
            issues.append(Issue("warning", n.field, "checkbox_disagreement",
                                f"Checkbox pairing says '{n.after or '∅'}', model said '{n.before or '∅'}'. "
                                "Kept the checkbox pairing.", {"before": n.before, "after": n.after}))
        elif n.kind in ("checkbox_fallback", "checkbox_multiple"):
            issues.append(Issue("warning", n.field, n.kind, n.message, dict(n.params)))
        else:
            issues.append(Issue("info", n.field, "auto_correction",
                                f"{n.message} ('{n.before or '∅'}' → '{n.after or '∅'}')",
                                {"reason": n.code, **n.params, "before": n.before, "after": n.after}))
    return issues


def _completeness(flat: dict[str, str]) -> tuple[dict[str, float], list[str]]:
    def pct(paths: list[str]) -> float:
        return round(100 * sum(1 for p in paths if flat[p]) / len(paths), 1) if paths else 100.0

    claimant = [p for p in flat if not p.startswith(MEDICAL_SECTION)]
    medical = [p for p in flat if p.startswith(MEDICAL_SECTION)]
    return (
        {
            "overall": pct(list(flat)),
            "claimant_sections": pct(claimant),
            "medical_institution_section": pct(medical),
            "key_fields": pct([p for p in KEY_FIELDS if p in flat]),
        },
        [p for p, v in flat.items() if not v],
    )


# --- entry point -----------------------------------------------------------------------


def validate(
    raw: dict[str, Any] | Form283,
    *,
    notes: list[Note] | None = None,
    uncertain_fields: list[str] | None = None,
    ocr: OcrResult | None = None,
    today: date | None = None,
) -> ValidationReport:
    raw_dict = raw.model_dump() if isinstance(raw, Form283) else raw
    form, schema_issues = _check_schema(raw_dict)
    if form is None:
        return ValidationReport(schema_valid=False, issues=schema_issues)

    issues = _check_formats(form) + _check_cross_fields(form, today or date.today()) + _check_signature(form)
    issues += _notes_to_issues(notes or [])
    flat = leaf_paths(form.model_dump())
    for path in uncertain_fields or []:
        if path in flat:
            issues.append(Issue("warning", path, "model_uncertain", "The extraction model marked this field uncertain"))

    confidence: dict[str, float | None] = {}
    form_type: dict[str, Any] | None = None
    if ocr is not None:
        form_type = detect_form_283(ocr)
        if not form_type["is_form_283"]:
            issues.append(Issue(
                "warning", "document", "not_form_283",
                "This does not look like form 283 (בל/283); fields may be empty or wrong. "
                f"Form markers found: {len(form_type['markers_found'])} of {len(FORM_283_MARKERS)}.",
                {"found": len(form_type["markers_found"]), "total": len(FORM_283_MARKERS)},
            ))
        issues += _check_free_text_injury_date(form, ocr)
        issues += _check_header_date_positions(form, ocr)
        confidence = _field_confidence(form, ocr)
        issues += _check_verbatim(confidence)
        for path, conf in confidence.items():
            if conf is not None and conf < LOW_OCR_CONFIDENCE:
                issues.append(Issue("warning", path, "low_ocr_confidence", f"OCR confidence {conf:.2f} for this value",
                                    {"conf": f"{conf:.2f}"}))

    completeness, empty = _completeness(flat)
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i.level], i.field != "document", i.field))  # document-level first
    return ValidationReport(True, issues, completeness, confidence, empty, form_type)
