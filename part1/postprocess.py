"""Deterministic clean-up after the LLM. Small, explicit rules that belong in code, not in a prompt.

Values the person wrote are never changed in meaning. Every rule that alters a value records a
`Note` so the UI/validation report shows exactly what was touched and why.

* ID: separators removed, digits kept **exactly as read** - never truncated, even with 10
  digits (the ס״ב check-digit box can merge into the run). Validation warns on length.
* Phones: the first box of each phone field has a *printed* "0" that OCR misreads (as 6 or 8
  on the sample forms). We restore that printed digit; we never alter handwritten digits.
* Dates: non-digits stripped, single-digit day/month zero-padded.
* Checkbox fields (gender, accident location, health fund): decided from the geometric
  checkbox->label pairing (`part1.layout`), which is deterministic and was correct on every
  sample; the LLM's value is the fallback when the group has no detected boxes, and every
  disagreement is recorded as a note.
"""

import re
from dataclasses import dataclass

from part1.layout import CheckboxLabel
from part1.schema import DateParts, Form283
from shared.text import digits_only, normalize_he

_PHONE_FIELDS = ("landlinePhone", "mobilePhone")
_DATE_FIELDS = ("dateOfBirth", "dateOfInjury", "formFillingDate", "formReceiptDateAtClinic")


# Printed option labels per checkbox group. "אחר" (other) keeps the LLM's free-text value.
CHECKBOX_GROUPS: dict[str, tuple[str, ...]] = {
    "gender": ("זכר", "נקבה"),
    "accidentLocation": (
        "במפעל", "ת. דרכים בעבודה", "ת. דרכים בדרך לעבודה/מהעבודה", "תאונה בדרך ללא רכב", "אחר",
    ),
    "medicalInstitutionFields.healthFundMember": (
        "כללית", "מאוחדת", "מכבי", "לאומית", "הנפגע אינו חבר בקופת חולים",
    ),
}
_OTHER = "אחר"


def _label_key(text: str) -> str:
    """Compare labels ignoring spacing/punctuation differences in OCR ("ת.דרכים" vs "ת. דרכים")."""
    return re.sub(r"[\s.\-/:]", "", normalize_he(text))


@dataclass(frozen=True)
class Note:
    field: str
    message: str
    before: str
    after: str


def _strip_all(data: dict) -> dict:
    return {k: _strip_all(v) if isinstance(v, dict) else v.strip() for k, v in data.items()}


def normalize_phone(raw: str) -> tuple[str, str | None]:
    """Return (value, reason-if-changed). Applies only the printed-leading-zero rule."""
    digits = digits_only(raw)
    if digits in ("", "0"):
        return "", ("only the printed 0 / no digits" if raw else None)
    if digits[0] != "0":
        if len(digits) == 10:
            return "0" + digits[1:], f"first box is a printed 0; OCR read it as '{digits[0]}'"
        if len(digits) == 9:
            return "0" + digits, "printed leading 0 was not captured by OCR"
    return digits, None


def _normalize_date(parts: DateParts) -> DateParts:
    day, month, year = (digits_only(p) for p in (parts.day, parts.month, parts.year))
    return DateParts(
        day=day.zfill(2) if len(day) == 1 else day,
        month=month.zfill(2) if len(month) == 1 else month,
        year=year,
    )


def checkbox_value(group: tuple[str, ...], checkboxes: list[CheckboxLabel]) -> tuple[str, int] | None:
    """(selected option, number selected) for a group, or None if none of its boxes were detected."""
    keys = {_label_key(option): option for option in group}
    found = [cb for cb in checkboxes if _label_key(cb.label) in keys]
    if not found:
        return None
    selected = [keys[_label_key(cb.label)] for cb in found if cb.selected]
    return (selected[0] if len(selected) == 1 else ""), len(selected)


def postprocess(form: Form283, checkboxes: list[CheckboxLabel] | None = None) -> tuple[Form283, list[Note]]:
    data = _strip_all(form.model_dump())
    notes: list[Note] = []

    def get_field(path: str) -> str:
        return data[path] if "." not in path else data[path.split(".")[0]][path.split(".")[1]]

    def set_field(path: str, new: str, reason: str | None) -> None:
        target, key = (data, path) if "." not in path else (data[path.split(".")[0]], path.split(".")[1])
        old = target[key]
        if new != old:
            target[key] = new
            if reason:
                notes.append(Note(path, reason, old, new))

    for path, group in CHECKBOX_GROUPS.items():
        decided = checkbox_value(group, checkboxes or [])
        if decided is None:
            continue  # no boxes detected for this group (e.g. poor scan): keep the LLM's reading
        value, n_selected = decided
        llm_value = get_field(path)
        if n_selected > 1:
            notes.append(Note(path, f"{n_selected} boxes ticked in this group; kept the model's reading",
                              llm_value, llm_value))
        elif value == _OTHER and llm_value and llm_value not in group:
            continue  # "other" ticked: the model's free-text description is the value
        elif value != llm_value:
            set_field(path, value, "set from the ticked checkbox (geometric label pairing); "
                                   "model read it differently")

    set_field("idNumber", digits_only(data["idNumber"]), "removed non-digit characters")
    for name in _PHONE_FIELDS:
        value, reason = normalize_phone(data[name])
        set_field(name, value, reason or "removed non-digit characters")
    set_field("address.postalCode", digits_only(data["address"]["postalCode"]), "removed non-digit characters")
    for name in _DATE_FIELDS:
        data[name] = _normalize_date(DateParts(**data[name])).model_dump()

    return Form283.model_validate(data), notes
