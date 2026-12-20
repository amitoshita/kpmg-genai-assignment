"""Bidirectional-text helpers: keep Hebrew and LTR fragments (numbers, IDs, phones, paths, Latin) in order.

Two output flavours:
* HTML (`iso_html`, `bdi`, `keep`) for everything rendered through gr.HTML / chat markdown: LTR fragments
  go into <bdi dir="ltr"> islands (the Unicode Bidi Algorithm treats them as isolated units).
* Plain text (`iso_text`) for Gradio's own labels, which are escaped and cannot contain HTML: the same
  fragments are wrapped in Unicode isolate characters (FSI ... PDI), which browsers render identically.

Single-token fragments (no spaces: numbers, phones like "2700*" or "03-9766111", IDs, field paths) are
also kept on one line, so "03-" is never separated from "9766111" and "ל-" never from its value.
"""

import html
import re

FSI = "\u2068"  # FIRST STRONG ISOLATE (invisible): starts an isolated run in plain text
PDI = "\u2069"  # POP DIRECTIONAL ISOLATE (invisible): ends it

_HEBREW = re.compile("[\u0590-\u05FF]")
_NON_HEBREW_RUN = re.compile("[^\u0590-\u05FF]+")
# Isolated cores inside a non-Hebrew run: letters/digits joined only by spaces and . , : / _ @ ' + - and the en dash (so
# "PDF / JPG / PNG", "03-9766111", "02/02/1999", "Azure Document Intelligence" are one core each), plus an
# attached leading "*"/"+" or trailing "*"/"%" ("2700*", "40%"). Symbols such as ₪, brackets and other
# punctuation stay outside, so they mirror and attach to the Hebrew around them.
_CORE = re.compile(r"[*+]?[A-Za-z0-9](?:[A-Za-z0-9 .,:/_@'+\u2013-]*[A-Za-z0-9])?[*%]?")  # \u2013 = en dash


def contains_hebrew(text: str) -> bool:
    return bool(_HEBREW.search(text))


# A Hebrew prefix letter (or two) written with a hyphen right before a value: "ל-0502...", "מ-'X'".
_PREFIX = re.compile("(^|[^\u05D0-\u05EA])([\u05D0-\u05EA]{1,2}-)$")


def _isolate(text: str, wrap) -> str:
    """Escape `text`, wrapping every LTR core with `wrap(core)`; a hyphenated Hebrew prefix stays with it."""
    out: list[str] = []
    pos = 0
    for run in _NON_HEBREW_RUN.finditer(text):
        for core in _CORE.finditer(run.group()):
            s, e = run.start() + core.start(), run.start() + core.end()
            lead = text[pos:s]
            prefix = _PREFIX.search(lead)
            if prefix:  # "ל-" + value: one unbreakable unit
                out.append(html.escape(lead[:prefix.start(2)]))
                out.append(keep(html.escape(prefix.group(2)) + wrap(text[s:e])))
            else:
                out.append(html.escape(lead) + wrap(text[s:e]))
            pos = e
    out.append(html.escape(text[pos:]))
    return "".join(out)


def _bdi_ltr(core: str) -> str:
    cls = ' class="keep"' if " " not in core else ""
    return f'<bdi dir="ltr"{cls}>{html.escape(core)}</bdi>'


def iso_html(text: object) -> str:
    """Escaped HTML with every LTR fragment isolated. Text without Hebrew is only escaped."""
    text = "" if text is None else str(text)
    return _isolate(text, _bdi_ltr) if contains_hebrew(text) else html.escape(text)


def iso_text(text: str) -> str:
    """Plain-text version for Gradio labels: LTR cores wrapped in FSI ... PDI."""
    if not contains_hebrew(text):
        return text
    out, pos = [], 0
    for run in _NON_HEBREW_RUN.finditer(text):
        for core in _CORE.finditer(run.group()):
            s, e = run.start() + core.start(), run.start() + core.end()
            out.append(text[pos:s] + FSI + text[s:e] + PDI)
            pos = e
    out.append(text[pos:])
    return "".join(out)


def bdi(value: object) -> str:
    """One dynamic value as an isolated island: RTL if it contains Hebrew, otherwise LTR (kept on one line)."""
    value = "" if value is None else str(value)
    if contains_hebrew(value):
        return f"<bdi>{iso_html(value)}</bdi>"
    return _bdi_ltr(value)


def keep(fragment_html: str) -> str:
    """Never break inside this fragment, e.g. 'ל-' followed by its value."""
    return f'<span class="keep">{fragment_html}</span>'


def chip(text: object) -> str:
    """A small LTR chip (field paths, codes)."""
    return f'<bdi dir="ltr" class="chip">{html.escape(str(text))}</bdi>'
