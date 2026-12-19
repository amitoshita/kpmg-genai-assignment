"""Hebrew-aware text normalization for comparison and matching.

Use only for *comparing* strings (eval, lookup keys). Stored and displayed values stay
exactly as written.
"""

import re
import unicodedata

_NIQQUD = re.compile(r"[֑-ׇ]")
_BIDI_CONTROLS = re.compile(r"[‎‏‪-‮⁦-⁩؜]")
_WHITESPACE = re.compile(r"\s+")
_PUNCT_MAP = str.maketrans({
    "״": '"',  # Hebrew gershayim ״
    "׳": "'",  # Hebrew geresh ׳
    "“": '"', "”": '"', "„": '"',
    "‘": "'", "’": "'",
    "–": "-", "—": "-",
})


def normalize_he(text: str) -> str:
    """NFC, unify geresh/gershayim and smart quotes, drop niqqud and bidi marks, collapse spaces."""
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_PUNCT_MAP)
    text = _NIQQUD.sub("", text)
    text = _BIDI_CONTROLS.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def digits_only(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def contains_hebrew(text: str) -> bool:
    return any("א" <= ch <= "ת" for ch in text)
