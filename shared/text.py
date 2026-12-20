"""Hebrew-aware text normalization for comparison and matching.

Use only for *comparing* strings (eval, lookup keys). Stored and displayed values stay
exactly as written.
"""

import os
import re
import unicodedata
from pathlib import Path

_NIQQUD = re.compile("[\u0591-\u05C7]")  # Hebrew points and cantillation marks
_BIDI_CONTROLS = re.compile("[\u200E\u200F\u202A-\u202E\u2066-\u2069\u061C]")  # bidi marks, overrides, isolates
_WHITESPACE = re.compile(r"\s+")
_PUNCT_MAP = str.maketrans({
    "\u05F4": '"',  # Hebrew gershayim
    "\u05F3": "'",  # Hebrew geresh
    "\u201C": '"', "\u201D": '"', "\u201E": '"',  # curly double quotes
    "\u2018": "'", "\u2019": "'",  # curly single quotes
    "\u2013": "-", "\u2014": "-",  # en / em dash
})


def normalize_he(text: str) -> str:
    """NFC, unify geresh/gershayim and smart quotes, drop niqqud and bidi marks, collapse spaces."""
    text = unicodedata.normalize("NFC", text)
    text = text.translate(_PUNCT_MAP)
    text = _NIQQUD.sub("", text)
    text = _BIDI_CONTROLS.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def atomic_write_bytes(path: "Path", data: bytes) -> None:
    """Write via a temp file + os.replace, so concurrent readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def digits_only(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def contains_hebrew(text: str) -> bool:
    return any("\u05D0" <= ch <= "\u05EA" for ch in text)  # alef..tav
