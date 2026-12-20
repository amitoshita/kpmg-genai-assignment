"""Hebrew wording of validation findings, rendered from each finding's stable code + params.

Validation produces English messages (used in logs, the CLI and evals). The UI shows findings in
its current language: Hebrew comes from these templates, and English from the original message.
Field paths are never translated. A missing template or parameter falls back to the English text,
so a finding is never shown empty.
"""

from typing import Any

DATE_NAMES_HE = {  # also used for header-label names
    "dateOfBirth": "תאריך הלידה",
    "dateOfInjury": "תאריך הפגיעה",
    "formFillingDate": "תאריך מילוי הטופס",
    "formReceiptDateAtClinic": "תאריך קבלת הטופס בקופה",
}

# Reasons for automatic corrections (postprocess.REASONS codes).
CORRECTIONS_HE = {
    "non_digits": "הוסרו תווים שאינם ספרות",
    "printed_zero_misread": "בתיבה הראשונה מודפס 0; ה-OCR קרא אותו כ-'{digit}'",
    "printed_zero_missing": "ה-0 המודפס בתחילת המספר לא נקלט ב-OCR",
    "phone_empty": "אין ספרות מלבד ה-0 המודפס",
}

MESSAGES_HE = {
    "schema": "מבנה ה-JSON אינו תקין: {msg}",
    "not_form_283": ("המסמך אינו נראה כמו טופס 283 (בל/283); השדות עלולים להיות ריקים או שגויים. "
                     "נמצאו {found} מתוך {total} סימני זיהוי של הטופס."),
    "id_not_digits": "מספר הזהות חייב להכיל ספרות בלבד",
    "id_10_digits": "נקראו 10 ספרות במקום 9; ייתכן שתיבת ספרת הביקורת (ס״ב) התמזגה. נשמר כפי שנכתב.",
    "id_length": "נקראו {n} ספרות במקום 9",
    "id_checksum": "ספרת הביקורת של מספר הזהות אינה תקינה; יש לבדוק מול הטופס",
    "mobile_format": "המספר '{value}' אינו מספר נייד ישראלי תקין (05X ועוד 7 ספרות)",
    "landline_format": "המספר '{value}' אינו מספר טלפון קווי ישראלי תקין (0X ועוד 7 ספרות, או 07X ועוד 7 ספרות)",
    "postal_code_format": "מיקוד ישראלי כולל 7 ספרות; '{value}' כולל {n}",
    "time_format": "השעה '{value}' אינה תקינה (פורמט HH:MM)",
    "date_partial": "{date} מולא באופן חלקי",
    "date_invalid": "{date} {written} אינו תאריך קיים",
    "date_year": "השנה ב{date} צריכה לכלול 4 ספרות",
    "date_order": "{later} ({later_date}) מוקדם מ{earlier} ({earlier_date}). נשמר כפי שנכתב.",
    "date_future": "{date} הוא בעתיד",
    "age_implausible": "הגיל בעת הפגיעה יוצא {age}, חריג לעובד עצמאי",
    "date_under_other_label": "הספרות האלה ממוקמות בטופס מתחת לכותרת '{other}'; ייתכן ששני התאריכים העליונים הוחלפו",
    "injury_date_mismatch": "תאריך הפגיעה בתיבות ({boxed}) שונה מהתאריך שנכתב בסעיף 3 ({written})",
    "signature_is_label": "בשדה החתימה מופיעה המילה המודפסת 'חתימה'; כנראה שלא נחתם",
    "signature_is_applicant_name": "החתימה זהה לשם המבקש; יש לוודא שאכן נחתם",
    "value_not_in_ocr": "הספרות האלה אינן מופיעות בטקסט שזוהה ב-OCR; ייתכן שנקראו שגוי או בסדר שגוי",
    "model_uncertain": "מודל החילוץ סימן את השדה הזה כלא ודאי",
    "low_ocr_confidence": "ביטחון OCR נמוך ({conf}) לערך הזה",
    "checkbox_disagreement": "לפי מיקום תיבות הסימון: '{after}'; המודל קרא: '{before}'. נשמר הערך לפי תיבות הסימון.",
    "checkbox_fallback": "לא ניתן היה לקבוע את הערך מתיבות הסימון באופן חד-משמעי; נשמרה קריאת המודל",
    "checkbox_multiple": "סומנו {n} תיבות בקבוצה הזו; נשמרה קריאת המודל",
    "auto_correction": "{reason} (שונה מ-'{before}' ל-'{after}')",
}


def _he_params(code: str, params: dict[str, Any]) -> dict[str, Any]:
    out = {k: ("∅" if v in ("", None) else v) for k, v in params.items()}
    for key in ("date", "later", "earlier", "other"):
        if key in out:
            out[key] = DATE_NAMES_HE.get(out[key], out[key])
    if code == "auto_correction":
        out["reason"] = CORRECTIONS_HE[params["reason"]].format(**out)
    return out


def localize(issue: dict[str, Any], lang: str) -> str:
    """Message of a finding (ValidationReport.to_dict() issue) in 'he' or 'en'."""
    if lang != "he":
        return issue["message"]
    try:
        return MESSAGES_HE[issue["code"]].format(**_he_params(issue["code"], issue.get("params", {})))
    except (KeyError, IndexError, ValueError):
        return issue["message"]
