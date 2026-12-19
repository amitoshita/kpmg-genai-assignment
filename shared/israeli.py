"""Israeli identifier and phone formats, shared by Part 1 validation and Part 2 collection."""

import re

MOBILE_RE = re.compile(r"^05\d{8}$")
# Landlines: 02/03/04/08/09 + 7 digits; 07x (VoIP/regional) numbers have 10 digits.
LANDLINE_RE = re.compile(r"^0(?:[23489]\d{7}|7\d{8})$")
POSTAL_CODE_RE = re.compile(r"^\d{7}$")


def id_checksum_ok(id_number: str) -> bool:
    """Israeli ID check digit (Luhn variant). Expects exactly 9 digits; anything else is False."""
    if not re.fullmatch(r"\d{9}", id_number):
        return False
    total = 0
    for i, ch in enumerate(id_number):
        d = int(ch) * (1 if i % 2 == 0 else 2)
        total += d // 10 + d % 10
    return total % 10 == 0
