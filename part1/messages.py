"""Validation findings and field labels in the UI language, rendered as bidi-safe HTML.

Validation emits English messages (for logs, the CLI and evals) plus a stable code and params.
The UI renders each finding from a template in its current language:

* static template text: Latin fragments (OCR, JSON, 05X, HH:MM) are isolated;
* every value is its own isolated island (<bdi>), so numbers, quoted values, IDs and Hebrew values
  keep their order inside text of the other direction;
* a hyphenated Hebrew prefix right before a value ("מ-", "ל-") is kept on one line with it.

Field paths are never translated. A missing template or parameter falls back to the English text.
"""

import html
import string
from typing import Any

from shared.bidi import _PREFIX, bdi, iso_html, keep

# --- field and date names ----------------------------------------------------------------

# (Hebrew, English) label of every leaf field; Hebrew wording follows the assignment's translation.
FIELD_LABELS: dict[str, tuple[str, str]] = {
    "lastName": ("שם משפחה", "Last name"),
    "firstName": ("שם פרטי", "First name"),
    "idNumber": ("מספר זהות", "ID number"),
    "gender": ("מין", "Gender"),
    "dateOfBirth": ("תאריך לידה", "Date of birth"),
    "address.street": ("כתובת · רחוב", "Address · street"),
    "address.houseNumber": ("כתובת · מספר בית", "Address · house number"),
    "address.entrance": ("כתובת · כניסה", "Address · entrance"),
    "address.apartment": ("כתובת · דירה", "Address · apartment"),
    "address.city": ("כתובת · ישוב", "Address · city"),
    "address.postalCode": ("כתובת · מיקוד", "Address · postal code"),
    "address.poBox": ("כתובת · תא דואר", "Address · P.O. box"),
    "landlinePhone": ("טלפון קווי", "Landline"),
    "mobilePhone": ("טלפון נייד", "Mobile"),
    "jobType": ("סוג העבודה", "Job type"),
    "dateOfInjury": ("תאריך הפגיעה", "Date of injury"),
    "timeOfInjury": ("שעת הפגיעה", "Time of injury"),
    "accidentLocation": ("מקום התאונה", "Accident location"),
    "accidentAddress": ("כתובת מקום התאונה", "Accident address"),
    "accidentDescription": ("תיאור התאונה", "Accident description"),
    "injuredBodyPart": ("האיבר שנפגע", "Injured body part"),
    "signature": ("חתימה", "Signature"),
    "formFillingDate": ("תאריך מילוי הטופס", "Form filling date"),
    "formReceiptDateAtClinic": ("תאריך קבלת הטופס בקופה", "Receipt date at the clinic"),
    "medicalInstitutionFields.healthFundMember": ("חבר בקופת חולים", "Health fund member"),
    "medicalInstitutionFields.natureOfAccident": ("מהות התאונה", "Nature of accident"),
    "medicalInstitutionFields.medicalDiagnoses": ("אבחנות רפואיות", "Medical diagnoses"),
}

DATE_NAMES = {
    "he": {"dateOfBirth": "תאריך הלידה", "dateOfInjury": "תאריך הפגיעה",
           "formFillingDate": "תאריך מילוי הטופס", "formReceiptDateAtClinic": "תאריך קבלת הטופס בקופה"},
    "en": {"dateOfBirth": "birth date", "dateOfInjury": "injury date",
           "formFillingDate": "form filling date", "formReceiptDateAtClinic": "clinic receipt date"},
}
DATE_NAMES_HE = DATE_NAMES["he"]  # kept for callers/tests

# --- templates ----------------------------------------------------------------------------
# Placeholders: {x} isolated value, {x:q} quoted isolated value, {x:t} trusted name (date names),
# {x:h} already-rendered HTML (nested correction reason).

CORRECTIONS = {
    "he": {
        "non_digits": "הוסרו תווים שאינם ספרות",
        "printed_zero_misread": "בתיבה הראשונה מודפס 0; ה-OCR קרא אותו כ-{digit:q}",
        "printed_zero_missing": "ה-0 המודפס בתחילת המספר לא נקלט ב-OCR",
        "phone_empty": "אין ספרות מלבד ה-0 המודפס",
    },
    "en": {
        "non_digits": "removed non-digit characters",
        "printed_zero_misread": "the first box is a printed 0; OCR read it as {digit:q}",
        "printed_zero_missing": "the printed leading 0 was not captured by OCR",
        "phone_empty": "only the printed 0 / no digits",
    },
}
CORRECTIONS_HE = CORRECTIONS["he"]

MESSAGES = {
    "he": {
        "schema": "מבנה ה-JSON אינו תקין: {msg}",
        "not_form_283": ("המסמך אינו נראה כמו טופס 283 (בל/283); השדות עלולים להיות ריקים או שגויים. "
                         "נמצאו {found} מתוך {total} סימני זיהוי של הטופס."),
        "id_not_digits": "מספר הזהות חייב להכיל ספרות בלבד",
        "id_10_digits": "נקראו 10 ספרות במקום 9; ייתכן שתיבת ספרת הביקורת (ס״ב) התמזגה. נשמר כפי שנכתב.",
        "id_length": "נקראו {n} ספרות במקום 9",
        "id_checksum": "ספרת הביקורת של מספר הזהות אינה תקינה; יש לבדוק מול הטופס",
        "mobile_format": "המספר {value:q} אינו מספר נייד ישראלי תקין (05X ועוד 7 ספרות)",
        "landline_format": "המספר {value:q} אינו מספר טלפון קווי ישראלי תקין (0X ועוד 7 ספרות, או 07X ועוד 7 ספרות)",
        "postal_code_format": "מיקוד ישראלי כולל 7 ספרות; {value:q} כולל {n}",
        "time_format": "השעה {value:q} אינה תקינה (פורמט HH:MM)",
        "date_partial": "{date:t} מולא באופן חלקי",
        "date_invalid": "{date:t} {written} אינו תאריך קיים",
        "date_year": "השנה ב{date:t} צריכה לכלול 4 ספרות",
        "date_order": "{later:t} ({later_date}) מוקדם מ{earlier:t} ({earlier_date}). נשמר כפי שנכתב.",
        "date_future": "{date:t} הוא בעתיד",
        "age_implausible": "הגיל בעת הפגיעה יוצא {age}, חריג לעובד עצמאי",
        "date_under_other_label": "הספרות האלה ממוקמות בטופס מתחת לכותרת {other:q}; ייתכן ששני התאריכים העליונים הוחלפו",
        "injury_date_mismatch": "תאריך הפגיעה בתיבות ({boxed}) שונה מהתאריך שנכתב בסעיף 3 ({written})",
        "signature_is_label": "בשדה החתימה מופיעה המילה המודפסת 'חתימה'; כנראה שלא נחתם",
        "signature_is_applicant_name": "החתימה זהה לשם המבקש; יש לוודא שאכן נחתם",
        "value_not_in_ocr": "הספרות האלה אינן מופיעות בטקסט שזוהה ב-OCR; ייתכן שנקראו שגוי או בסדר שגוי",
        "model_uncertain": "מודל החילוץ סימן את השדה הזה כלא ודאי",
        "low_ocr_confidence": "ביטחון OCR נמוך ({conf}) לערך הזה",
        "checkbox_disagreement": "לפי מיקום תיבות הסימון: {after:q}; המודל קרא: {before:q}. נשמר הערך לפי תיבות הסימון.",
        "checkbox_fallback": "לא ניתן היה לקבוע את הערך מתיבות הסימון באופן חד-משמעי; נשמרה קריאת המודל",
        "checkbox_multiple": "סומנו {n} תיבות בקבוצה הזו; נשמרה קריאת המודל",
        "auto_correction": "{reason:h} (שונה מ-{before:q} ל-{after:q})",
    },
    "en": {
        "schema": "Invalid JSON structure: {msg}",
        "not_form_283": ("This does not look like form 283 (בל/283); fields may be empty or wrong. "
                         "Form markers found: {found} of {total}."),
        "id_not_digits": "ID must contain digits only",
        "id_10_digits": "10 digits read, expected 9; the check-digit box may have been merged. Kept as written.",
        "id_length": "{n} digits read, expected 9",
        "id_checksum": "Fails the Israeli ID check digit; verify against the form",
        "mobile_format": "{value:q} is not an Israeli mobile number (05X + 7 digits)",
        "landline_format": "{value:q} is not a valid Israeli landline (0X + 7 digits, or 07X + 7 digits)",
        "postal_code_format": "Israeli postal codes have 7 digits; {value:q} has {n}",
        "time_format": "{value:q} is not a valid HH:MM time",
        "date_partial": "The {date:t} is only partially filled",
        "date_invalid": "The {date:t} {written} is not a real date",
        "date_year": "The {date:t} year should have 4 digits",
        "date_order": "The {later:t} ({later_date}) is before the {earlier:t} ({earlier_date}). Kept as written.",
        "date_future": "The {date:t} is in the future",
        "age_implausible": "Age at injury would be {age}, which is unusual for a self-employed worker",
        "date_under_other_label": ("These digits sit under the label of the {other:t} on the form; "
                                   "the two header dates may be swapped"),
        "injury_date_mismatch": "The boxed injury date ({boxed}) differs from the date written in section 3 ({written})",
        "signature_is_label": "The signature contains the printed label 'חתימה'; likely no signature was written",
        "signature_is_applicant_name": "The signature equals the applicant name; verify a signature was written",
        "value_not_in_ocr": "These digits do not appear in the OCR text; the value may be misread or reordered",
        "model_uncertain": "The extraction model marked this field uncertain",
        "low_ocr_confidence": "OCR confidence {conf} for this value",
        "checkbox_disagreement": "Checkbox pairing says {after:q}, the model said {before:q}. Kept the checkbox pairing.",
        "checkbox_fallback": "Checkbox pairing not usable (ambiguous); kept the model's reading",
        "checkbox_multiple": "{n} boxes ticked in this group; kept the model's reading",
        "auto_correction": "{reason:h} (changed from {before:q} to {after:q})",
    },
}
MESSAGES_HE = MESSAGES["he"]

# --- rendering ----------------------------------------------------------------------------

_FORMATTER = string.Formatter()


def _value_html(value: Any, spec: str, lang: str) -> str:
    if spec == "h":
        return str(value)  # already rendered by this module
    text = "∅" if value in ("", None) else str(value)
    if spec == "t":
        return iso_html(DATE_NAMES[lang].get(text, text))
    if spec == "q":
        return bdi(f"'{text}'")
    return bdi(text)


def render_template(template: str, params: dict[str, Any], lang: str) -> str:
    """Render a plain-text template to bidi-safe HTML (see module docstring). Raises KeyError on a missing param."""
    out: list[str] = []
    for literal, name, spec, _ in _FORMATTER.parse(template):
        prefix = _PREFIX.search(literal) if name is not None else None
        if prefix:  # "מ-" + value on one line
            out.append(iso_html(literal[:prefix.start(2)]))
            out.append(keep(html.escape(prefix.group(2)) + _value_html(params[name], spec or "", lang)))
            continue
        out.append(iso_html(literal))
        if name is not None:
            out.append(_value_html(params[name], spec or "", lang))
    return "".join(out)


def localize(issue: dict[str, Any], lang: str) -> str:
    """Finding message (ValidationReport.to_dict() issue) as bidi-safe HTML in 'he' or 'en'."""
    lang = "he" if lang == "he" else "en"
    params = dict(issue.get("params", {}))
    try:
        if issue["code"] == "auto_correction":
            params["reason"] = render_template(CORRECTIONS[lang][params["reason"]], params, lang)
        return render_template(MESSAGES[lang][issue["code"]], params, lang)
    except (KeyError, IndexError, ValueError):
        return iso_html(issue.get("message", ""))


def field_label(path: str, lang: str) -> str:
    he, en = FIELD_LABELS.get(path, (path, path))
    return he if lang == "he" else en

