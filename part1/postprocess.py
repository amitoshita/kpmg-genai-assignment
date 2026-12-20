"""Deterministic clean-up after the LLM. Small, explicit rules that belong in code, not in a prompt.

Values the person wrote are never changed in meaning. Every rule that alters a value records a
`Note` so the UI/validation report shows exactly what was touched and why.

* ID: separators removed, digits kept **exactly as read** - never truncated, even with 10
  digits (the ס״ב check-digit box can merge into the run). Validation warns on length.
* Phones: the first box of each phone field has a *printed* "0" that OCR misreads (as 6 or 8
  on the sample forms). We restore that printed digit; we never alter handwritten digits.
* Dates: non-digits stripped, single-digit day/month zero-padded.
* Checkbox fields (gender, accident location, health fund): decided from the geometric
  checkbox->label pairing (`part1.layout`) **only when it is unambiguous** - every option of
  the group found exactly once with a reliable label and at most one box ticked. Otherwise the
  LLM's value is kept and a note says why. Disagreements are kept as notes (kind
  "checkbox_disagreement") and become validation warnings: they are an accuracy signal.
* Phones: the printed-0 fix applies only if the result is a plausible Israeli number.
"""

import dataclasses
import re
from dataclasses import dataclass
from typing import Literal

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


NoteKind = Literal["correction", "checkbox_disagreement", "checkbox_fallback", "checkbox_multiple"]


@dataclass(frozen=True)
class Note:
    field: str
    message: str
    before: str
    after: str
    kind: NoteKind = "correction"
    code: str = ""  # stable reason code, used to localise the message (part1/messages.py)
    params: dict[str, str] = dataclasses.field(default_factory=dict)


def _strip_all(data: dict) -> dict:
    return {k: _strip_all(v) if isinstance(v, dict) else v.strip() for k, v in data.items()}


# After restoring the printed 0 the number must look like an Israeli phone of the right kind. Mobile:
# 05X + 7 digits. Landline/any: 0 + area/prefix digit 2-9 + 7 or 8 more digits (kept loose on purpose:
# the sample forms contain 10-digit "09" landlines as written). Otherwise the digits stay untouched
# and validation flags the field.
_PLAUSIBLE_PHONE = {"mobile": re.compile(r"^05\d{8}$"), "any": re.compile(r"^0[2-9]\d{7,8}$")}


REASONS = {
    "non_digits": "removed non-digit characters",
    "printed_zero_misread": "first box is a printed 0; OCR read it as '{digit}'",
    "printed_zero_missing": "printed leading 0 was not captured by OCR",
    "phone_empty": "only the printed 0 / no digits",
}


def _phone_fix(raw: str, kind: str = "any") -> tuple[str, str | None, dict[str, str]]:
    """(value, reason code or None, params). Applies only the printed-leading-zero rule.

    The first box of every phone field holds a printed 0. If OCR's run doesn't start with 0, either
    that printed 0 was misread as another digit (replace it) or it wasn't captured at all (prepend it).
    Both explanations are tried in that order; the first one that yields a plausible number wins.
    """
    digits = digits_only(raw)
    if digits in ("", "0"):
        return "", ("phone_empty" if raw else None), {}
    if digits[0] != "0":
        plausible = _PLAUSIBLE_PHONE[kind]
        if plausible.match("0" + digits[1:]):
            return "0" + digits[1:], "printed_zero_misread", {"digit": digits[0]}
        if plausible.match("0" + digits):
            return "0" + digits, "printed_zero_missing", {}
    return digits, None, {}


def normalize_phone(raw: str, kind: str = "any") -> tuple[str, str | None]:
    """Return (value, reason-if-changed). Applies only the printed-leading-zero rule."""
    value, code, params = _phone_fix(raw, kind)
    return value, (REASONS[code].format(**params) if code else None)


def _normalize_date(parts: DateParts) -> DateParts:
    day, month, year = (digits_only(p) for p in (parts.day, parts.month, parts.year))
    return DateParts(
        day=day.zfill(2) if len(day) == 1 else day,
        month=month.zfill(2) if len(month) == 1 else month,
        year=year,
    )


@dataclass(frozen=True)
class GroupDecision:
    value: str | None  # the ticked option ("" = none ticked); None = geometry can't decide
    n_selected: int
    reason: str  # why it could not decide, for the note


def checkbox_value(group: tuple[str, ...], checkboxes: list[CheckboxLabel]) -> GroupDecision:
    """Decide a checkbox group from geometry, refusing whenever the evidence is incomplete."""
    keys = {_label_key(option): option for option in group}
    found = [cb for cb in checkboxes if _label_key(cb.label) in keys]
    if not found:
        return GroupDecision(None, 0, "no checkboxes of this group detected")
    unreliable = [cb for cb in found if not cb.reliable]
    # Boxes with no usable label sitting in this group's row could be this group's options.
    orphans = [cb for cb in checkboxes if not cb.label and any(o in cb.row_text for o in group)]
    seen = [keys[_label_key(cb.label)] for cb in found]
    missing = [o for o in group if o not in seen]
    duplicated = {o for o in seen if seen.count(o) > 1}
    selected = [keys[_label_key(cb.label)] for cb in found if cb.selected]
    if unreliable or orphans or missing or duplicated:
        problems = [cb.ambiguity for cb in unreliable] + (["unlabeled box in this row"] if orphans else [])
        problems += [f"option not found: {o}" for o in missing] + [f"option found twice: {o}" for o in duplicated]
        return GroupDecision(None, len(selected), "; ".join(p for p in problems if p))
    if len(selected) > 1:
        return GroupDecision(None, len(selected), f"{len(selected)} boxes ticked in this group")
    return GroupDecision(selected[0] if selected else "", len(selected), "")


def postprocess(form: Form283, checkboxes: list[CheckboxLabel] | None = None) -> tuple[Form283, list[Note]]:
    data = _strip_all(form.model_dump())
    notes: list[Note] = []

    def get_field(path: str) -> str:
        return data[path] if "." not in path else data[path.split(".")[0]][path.split(".")[1]]

    def set_field(path: str, new: str, code: str, params: dict[str, str] | None = None) -> None:
        target, key = (data, path) if "." not in path else (data[path.split(".")[0]], path.split(".")[1])
        old = target[key]
        if new != old:
            target[key] = new
            message = REASONS[code].format(**(params or {}))
            notes.append(Note(path, message, old, new, code=code, params=params or {}))

    for path, group in CHECKBOX_GROUPS.items():
        llm_value = get_field(path)
        decision = checkbox_value(group, checkboxes or [])
        if decision.value is None:
            kind: NoteKind = "checkbox_multiple" if decision.n_selected > 1 else "checkbox_fallback"
            notes.append(Note(path, f"checkbox pairing not used ({decision.reason}); kept the model's reading",
                              llm_value, llm_value, kind, code=kind, params={"n": str(decision.n_selected)}))
        elif decision.value == _OTHER and llm_value and llm_value not in group:
            continue  # "other" ticked: the model's free-text description is the value
        elif decision.value != llm_value:
            data_path = path.split(".")
            target = data if len(data_path) == 1 else data[data_path[0]]
            target[data_path[-1]] = decision.value
            notes.append(Note(path, "checkbox pairing and model disagree; kept the checkbox pairing",
                              llm_value, decision.value, "checkbox_disagreement", code="checkbox_disagreement"))

    set_field("idNumber", digits_only(data["idNumber"]), "non_digits")
    for name in _PHONE_FIELDS:
        value, code, params = _phone_fix(data[name], "mobile" if name == "mobilePhone" else "any")
        set_field(name, value, code or "non_digits", params)
    set_field("address.postalCode", digits_only(data["address"]["postalCode"]), "non_digits")
    for name in _DATE_FIELDS:
        data[name] = _normalize_date(DateParts(**data[name])).model_dump()

    return Form283.model_validate(data), notes
