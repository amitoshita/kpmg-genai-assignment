"""Bidi helpers (shared/bidi.py) and the labels that depend on them."""

import pytest

from shared.bidi import FSI, PDI, bdi, chip, iso_html, iso_text, keep


def test_fsi_pdi_are_the_unicode_isolates():
    assert (FSI, PDI) == ("\u2068", "\u2069")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("טופס (PDF / JPG / PNG)", "טופס (" + FSI + "PDF / JPG / PNG" + PDI + ")"),  # parens stay outside
        ("פרטי OCR (מה שהמודל ראה)", "פרטי " + FSI + "OCR" + PDI + " (מה שהמודל ראה)"),
        ("ה-JSON שחולץ", "ה-" + FSI + "JSON" + PDI + " שחולץ"),
        ("English only (PDF)", "English only (PDF)"),                                   # no Hebrew: unchanged
    ],
)
def test_iso_text_for_gradio_labels(text, expected):
    assert iso_text(text) == expected


def test_iso_html_isolates_ltr_runs_keeps_punctuation_outside_and_escapes():
    out = iso_html("80% הנחה עד 1000 ₪, <b>")
    assert out.startswith('<bdi dir="ltr" class="keep">80%</bdi> הנחה עד <bdi dir="ltr" class="keep">1000</bdi> ₪')
    assert "<b>" not in out and "&lt;" in out and "&gt;" in out  # escaped, never live HTML
    assert "₪, " in out  # the currency sign and punctuation stay outside the LTR islands


def test_phone_tokens_never_split_and_prefix_stays_with_value():
    out = iso_html("להתקשר ל-2700* או 03-9766111 שלוחה 3")
    assert '<span class="keep">ל-<bdi dir="ltr" class="keep">2700*</bdi></span>' in out
    assert '<bdi dir="ltr" class="keep">03-9766111</bdi>' in out


def test_multi_word_latin_is_isolated_but_may_wrap():
    assert '<bdi dir="ltr">Azure Document Intelligence</bdi>' in iso_html("OCR עם Azure Document Intelligence")


def test_bdi_direction_follows_content():
    assert bdi("0502474947") == '<bdi dir="ltr" class="keep">0502474947</bdi>'
    assert bdi("הנפגע אינו חבר").startswith("<bdi>")


def test_keep_and_chip():
    assert keep("x") == '<span class="keep">x</span>'
    assert chip("address.postalCode") == '<bdi dir="ltr" class="chip">address.postalCode</bdi>'


def test_part1_hebrew_labels_with_latin_are_isolated():
    from part1.app import TEXT

    for key in ("file", "json", "download", "ocr", "markdown"):
        assert FSI in iso_text(TEXT["he"][key]) and PDI in iso_text(TEXT["he"][key]), key


def test_numeric_ranges_with_an_en_dash_stay_in_order():
    assert '<bdi dir="ltr" class="keep">1\u20134</bdi>' in iso_html("סעיפי התובע (1\u20134) ותאריכים")
