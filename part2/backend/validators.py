"""Server-side validation of user details collected by the LLM.

The LLM extracts values from free conversation; this module decides what is acceptable.
Rejections are returned to the LLM as tool results so it can ask the user to fix them in
natural language. Error messages are English; the model relays them in the user's language.

Canonical values are Hebrew (מכבי / מאוחדת / כללית, זהב / כסף / ארד) because the knowledge
base is keyed by them; English and common spelling variants are accepted.
"""

import re
from typing import Any

from shared.israeli import id_checksum_ok
from shared.text import normalize_he

HMOS = ("מכבי", "מאוחדת", "כללית")
TIERS = ("זהב", "כסף", "ארד")
GENDERS = ("זכר", "נקבה", "אחר")

_SYNONYMS: dict[str, dict[str, tuple[str, ...]]] = {
    "hmo": {
        "מכבי": ("מכבי", "מכבי שירותי בריאות", "maccabi", "makabi", "maccabi healthcare services"),
        "מאוחדת": ("מאוחדת", "קופת חולים מאוחדת", "meuhedet", "meuchedet", "meuhedet health fund"),
        "כללית": ("כללית", "שירותי בריאות כללית", "clalit", "klalit", "clalit health services"),
    },
    "tier": {
        "זהב": ("זהב", "gold"),
        "כסף": ("כסף", "silver"),
        "ארד": ("ארד", "bronze"),
    },
    "gender": {
        "זכר": ("זכר", "גבר", "male", "man", "m"),
        "נקבה": ("נקבה", "אישה", "אשה", "female", "woman", "f"),
        "אחר": ("אחר", "other", "non-binary", "nonbinary"),
    },
}
_NAME_RE = re.compile(r"^[A-Za-zא-ת][A-Za-zא-ת '\-׳״\"]{0,49}$")

PROFILE_FIELDS = ("first_name", "last_name", "id_number", "gender", "age", "hmo", "hmo_card_number", "tier")


def normalize_choice(kind: str, value: str) -> str | None:
    key = normalize_he(value).lower().strip(" .")
    for canonical, variants in _SYNONYMS[kind].items():
        if key in variants:
            return canonical
    return None


def _digits(value: Any) -> str:
    return re.sub(r"[\s\-]", "", str(value))


def validate_field(name: str, value: Any, *, enforce_id_checksum: bool) -> tuple[Any, str | None, str | None]:
    """Return (normalised value, error, warning). A non-None error means the value is rejected."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "empty value", None
    if name in ("first_name", "last_name"):
        text = re.sub(r"\s+", " ", str(value)).strip()
        if not _NAME_RE.match(text):
            return None, "must be 1-50 letters (Hebrew or English), spaces, hyphens or apostrophes", None
        return text, None, None
    if name == "id_number":
        digits = _digits(value)
        if not re.fullmatch(r"\d{9}", digits):
            return None, f"Israeli ID must be exactly 9 digits (got {len(digits)} characters)", None
        if not id_checksum_ok(digits):
            if enforce_id_checksum:
                return None, "this ID number fails the Israeli ID check digit", None
            return digits, None, "ID fails the check digit; accepted, but you may ask the user to double-check once"
        return digits, None, None
    if name == "hmo_card_number":
        digits = _digits(value)
        if not re.fullmatch(r"\d{9}", digits):
            return None, f"HMO card number must be exactly 9 digits (got {len(digits)} characters)", None
        return digits, None, None
    if name == "age":
        try:
            age = int(str(value).strip())
        except ValueError:
            return None, "age must be a whole number", None
        if not 0 <= age <= 120:
            return None, "age must be between 0 and 120", None
        return age, None, None
    if name in ("hmo", "tier", "gender"):
        canonical = normalize_choice(name, str(value))
        if canonical is None:
            allowed = {"hmo": HMOS, "tier": TIERS, "gender": GENDERS}[name]
            return None, f"must be one of: {', '.join(allowed)}", None
        return canonical, None, None
    raise KeyError(name)


def validate_updates(
    updates: dict[str, Any], *, enforce_id_checksum: bool,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    """Validate the non-null fields of an update. Returns (accepted, errors, warnings)."""
    accepted, errors, warnings = {}, {}, {}
    for name, value in updates.items():
        if name not in PROFILE_FIELDS or value is None:
            continue
        normalised, error, warning = validate_field(name, value, enforce_id_checksum=enforce_id_checksum)
        if error:
            errors[name] = error
        else:
            accepted[name] = normalised
            if warning:
                warnings[name] = warning
    return accepted, errors, warnings
