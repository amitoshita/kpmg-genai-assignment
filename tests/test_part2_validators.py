import pytest

from part2.backend.validators import normalize_choice, validate_field, validate_updates


def v(name, value, enforce=False):
    return validate_field(name, value, enforce_id_checksum=enforce)


@pytest.mark.parametrize("raw", ["000000018", "000 000 018", "000-000-018"])
def test_valid_id_with_separators(raw):
    assert v("id_number", raw) == ("000000018", None, None)


@pytest.mark.parametrize("raw", ["12345678", "1234567890", "12345678a", "8775245631"])
def test_id_must_be_exactly_9_digits(raw):
    value, error, _ = v("id_number", raw)
    assert value is None and "9 digits" in error


def test_checksum_is_soft_by_default_and_blocking_when_enforced():
    # 123456789 is the classic reviewer test ID; it fails the check digit.
    value, error, warning = v("id_number", "123456789")
    assert value == "123456789" and error is None and "check digit" in warning
    value, error, _ = v("id_number", "123456789", enforce=True)
    assert value is None and "check digit" in error


def test_sample_form_id_fails_checksum_but_is_accepted_softly():
    assert v("id_number", "022456120")[0] == "022456120"


@pytest.mark.parametrize(("raw", "ok"), [("987654321", True), ("98765432", False), ("9876543210", False)])
def test_card_number(raw, ok):
    assert (v("hmo_card_number", raw)[0] is not None) is ok


@pytest.mark.parametrize(("raw", "expected"), [(0, 0), (120, 120), ("34", 34), (-1, None), (121, None), ("abc", None)])
def test_age_bounds(raw, expected):
    assert v("age", raw)[0] == expected


@pytest.mark.parametrize(
    ("kind", "raw", "canonical"),
    [
        ("hmo", "Maccabi", "מכבי"), ("hmo", "  clalit ", "כללית"), ("hmo", "מאוחדת", "מאוחדת"),
        ("hmo", "Meuhedet", "מאוחדת"), ("tier", "Gold", "זהב"), ("tier", "ארד", "ארד"), ("tier", "silver", "כסף"),
        ("gender", "female", "נקבה"), ("gender", "אישה", "נקבה"), ("gender", "Male", "זכר"),
        ("hmo", "לאומית", None), ("tier", "platinum", None),
    ],
)
def test_choice_normalisation(kind, raw, canonical):
    assert normalize_choice(kind, raw) == canonical


@pytest.mark.parametrize(("raw", "ok"), [("דנה", True), ("Mary-Jane", True), ("O'Brien", True), ("בן-חיים", True),
                                         ("משתמש0", False), ("", False), ("x" * 51, False)])
def test_names(raw, ok):
    assert (v("first_name", raw)[0] is not None) is ok


def test_validate_updates_splits_accepted_and_rejected_and_ignores_nulls():
    accepted, errors, warnings = validate_updates(
        {"first_name": "דנה", "id_number": "12345678", "hmo": "Clalit", "age": None, "unknown": "x"},
        enforce_id_checksum=False,
    )
    assert accepted == {"first_name": "דנה", "hmo": "כללית"}
    assert set(errors) == {"id_number"} and warnings == {}
