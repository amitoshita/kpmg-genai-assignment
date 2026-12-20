"""Shared look & feel for both Gradio UIs: theme, CSS, page-direction switching, HTML helpers.

Hebrew-first: the page starts RTL (`<html dir="rtl" lang="he">`) and a language toggle flips it
to LTR. Direction is set on <html>, so Gradio's flex layout mirrors on its own (side panels swap
sides, inputs and buttons flip). Chat text additionally uses `unicode-bidi: plaintext`, so each
paragraph follows its own first strong character whatever the page direction is.

All HTML built here escapes its inputs: names and other user values end up in gr.HTML.
"""

import html

import gradio as gr

from shared.bidi import iso_html

ACCENT = gr.themes.Color(
    c50="#eef6ff", c100="#d9eaff", c200="#bcdaff", c300="#8ec3ff", c400="#59a2fb",
    c500="#337ff5", c600="#1d62ea", c700="#164dd6", c800="#183fad", c900="#1a3a88", c950="#142554",
)

THEME = gr.themes.Soft(
    primary_hue=ACCENT,
    neutral_hue="slate",
    radius_size="lg",
    spacing_size="md",
    font=[gr.themes.GoogleFont("Rubik"), "Segoe UI", "Arial", "system-ui", "sans-serif"],
    font_mono=[gr.themes.GoogleFont("JetBrains Mono"), "ui-monospace", "monospace"],
).set(
    body_background_fill="#f4f6fb",
    block_background_fill="#ffffff",
    block_border_width="1px",
    block_border_color="#e5e9f2",
    block_shadow="0 1px 2px rgba(16, 24, 40, 0.04)",
    button_primary_background_fill="*primary_600",
    button_primary_background_fill_hover="*primary_700",
    button_secondary_background_fill="#ffffff",
    button_secondary_border_color="#d0d7e5",
)

# Runs once on page load: Hebrew RTL is the default.
HEAD = """
<script>
  document.documentElement.setAttribute("dir", "rtl");
  document.documentElement.setAttribute("lang", "he");
</script>
"""

# Client-side handler for the language toggle (first input is the toggle's value).
SET_DIRECTION_JS = """
(lang, ...rest) => {
  const he = lang === "עברית";
  document.documentElement.setAttribute("dir", he ? "rtl" : "ltr");
  document.documentElement.setAttribute("lang", he ? "he" : "en");
  return [lang, ...rest];
}
"""

LANG_CHOICES = ["עברית", "English"]

CSS = """
.gradio-container { max-width: 1240px !important; margin: 0 auto !important; }
footer { display: none !important; }
html[dir="rtl"] .gradio-container { text-align: right; }

/* Header; the language toggle sits on its own row so the title never gets squeezed */
#lang-row { justify-content: flex-end; }
#lang-toggle { flex-grow: 0 !important; }
.app-header { padding: 6px 4px 2px; }
.app-header h1 { font-size: 1.65rem; font-weight: 700; margin: 0 0 4px; color: #0f172a; }
.app-header p { margin: 0 0 10px; color: #475569; font-size: 0.98rem; }
.badges { display: flex; gap: 8px; flex-wrap: wrap; }
.badge { display: inline-flex; align-items: center; gap: 6px; padding: 3px 12px; border-radius: 999px;
         font-size: 0.82rem; font-weight: 500; border: 1px solid transparent; white-space: nowrap; }
.badge-maccabi { background: #e8f1ff; color: #1d4ed8; border-color: #c7dcff; }
.badge-meuhedet { background: #fff3e6; color: #b45309; border-color: #fde0bd; }
.badge-clalit { background: #e9f8f1; color: #047857; border-color: #c4ecd9; }
.badge-gold { background: #fff7d6; color: #92650a; border-color: #f6e19a; }
.badge-silver { background: #f1f4f8; color: #475569; border-color: #dde3ec; }
.badge-bronze { background: #fbeee6; color: #9a4b1c; border-color: #f2d3c0; }
.badge-neutral { background: #f1f5f9; color: #334155; border-color: #e2e8f0; }

/* Status pills */
.pill { display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: 999px;
        font-size: 0.85rem; font-weight: 600; }
.pill::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
.pill-collecting { background: #fff7e6; color: #b45309; }
.pill-confirm { background: #fff1e7; color: #c2410c; }
.pill-qa, .pill-ok { background: #e7f7ee; color: #047857; }
.pill-error { background: #fdecec; color: #b42318; }
.pill-warning { background: #fff6e0; color: #a15c07; }
.pill-info { background: #eaf2ff; color: #1d4ed8; }

/* Cards */
.card { background: #fff; border: 1px solid #e5e9f2; border-radius: 14px; padding: 16px 18px; }
.card h3 { margin: 0 0 10px; font-size: 1.05rem; font-weight: 600; color: #0f172a; }
.field-list { list-style: none; padding: 0; margin: 12px 0 0; }
.field-list li { display: flex; justify-content: space-between; gap: 12px; padding: 7px 0;
                 border-bottom: 1px dashed #edf0f6; font-size: 0.92rem; }
.field-list li:last-child { border-bottom: 0; }
.field-list .label { color: #64748b; }
.field-list .value { color: #0f172a; font-weight: 500; unicode-bidi: plaintext; }
.field-list .empty { color: #cbd5e1; }
.muted { color: #94a3b8; font-size: 0.8rem; }
details.debug { margin-top: 12px; }
details.debug summary { cursor: pointer; color: #94a3b8; font-size: 0.8rem; }
details.debug code { font-size: 0.75rem; }

/* Chat. The built-in "clear" icon would clear the display but not the session state: hidden. */
#chat button.icon-button { display: none !important; }  /* the only icon button left: "clear" (label is localised) */
#chat { border-radius: 14px; }
#chat .message-content, #chat .message-content p, #chat .message-content li { unicode-bidi: plaintext; text-align: start; }
/* Bubbles size to their content. The width cap is on the row (Gradio: calc(100% - 60px)); a percentage
   max-width here would be relative to a shrink-to-fit wrapper and squeeze short messages like "שלום". */
#chat .message { max-width: none; min-width: 3.5rem; width: fit-content; padding: 10px 14px; line-height: 1.55;
  font-size: 0.97rem; word-break: normal; overflow-wrap: break-word; }
#chat .message.user { background: #1d62ea !important; border-color: #1d62ea !important; }
#chat .message.user, #chat .message.user * { color: #fff !important; }
/* Sides follow the page direction (WhatsApp-style mirroring in Hebrew): Gradio places bot/user rows with
   flow-relative alignment but forces `direction: ltr` on .message-wrap; inheriting the direction mirrors them. */
#chat .message-wrap { direction: inherit !important; }
#chat .message.bot { background: #fff !important; border: 1px solid #e5e9f2 !important; }
#chat .message-buttons, #chat .copy-button, #chat [aria-label="Copy message"] { opacity: 0.25; }
#chat .message-wrap:hover .message-buttons { opacity: 0.7; }
details.sources { margin-top: 10px; border-top: 1px solid #edf0f6; padding-top: 6px; font-size: 0.82rem; color: #64748b; }
details.sources summary { cursor: pointer; color: #64748b; font-weight: 500; }
details.sources table { width: 100%; border-collapse: collapse; margin-top: 6px; font-size: 0.8rem; }
details.sources th, details.sources td { border-bottom: 1px solid #eef1f6; padding: 4px 6px; text-align: start;
  unicode-bidi: plaintext; }
details.sources .contact { margin-top: 6px; unicode-bidi: plaintext; }

/* Validation report (Part 1) */
.alert-banner { background: #fdecec; border: 1px solid #f5c2c0; color: #8a1c14; border-radius: 12px; padding: 12px 14px;
  margin: 4px 0 12px; font-size: 0.9rem; line-height: 1.5; }
.alert-banner strong { display: block; margin-bottom: 2px; }
.progress { height: 8px; background: #edf0f6; border-radius: 999px; overflow: hidden; margin: 4px 0 10px; }
.progress > span { display: block; height: 100%; background: #1d62ea; border-radius: 999px; }
.metric-row { display: flex; justify-content: space-between; font-size: 0.88rem; color: #334155; }
.findings { list-style: none; padding: 0; margin: 8px 0 0; }
.findings li { display: flex; gap: 10px; align-items: flex-start; padding: 8px 0; border-bottom: 1px solid #f0f2f7;
               font-size: 0.88rem; }
.findings li:last-child { border-bottom: 0; }
.findings .pill { flex: 0 0 auto; font-size: 0.75rem; padding: 2px 9px; }
.findings .msg { color: #475569; unicode-bidi: plaintext; }
#json-out, #json-out * { direction: ltr; text-align: left; }
/* JSON stays LTR, but each token is its own bidi island: a Hebrew string value ("אבן יהודה") renders as a
   correct RTL run (quotes included) instead of being reordered with its neighbours. CodeMirror's token
   classes are generated, so the rule targets every token span. */
#json-out .cm-line span { unicode-bidi: plaintext; }

/* ---- Bidi ---------------------------------------------------------------------------------------- */
.keep { white-space: nowrap; }
.msg, .field-list li, .fields-table td, .fields-table th, details.sources td, .contact { unicode-bidi: plaintext; }
.chips { display: flex; flex-wrap: wrap; gap: 4px; }
.chip { display: inline-block; direction: ltr; unicode-bidi: isolate; font-family: ui-monospace, monospace;
  font-size: 0.74rem; color: #334155; background: #f1f5f9; border: 1px solid #e2e8f0; border-radius: 6px;
  padding: 1px 6px; }
.fields-table { width: 100%; border-collapse: collapse; font-size: 0.9rem; border: none !important; }
.fields-table th, .fields-table td, .fields-table tr { border: none !important; border-bottom: 1px solid #eef1f6 !important;
  background: transparent !important; }
.fields-table th, .fields-table td { padding: 7px 8px; border-bottom: 1px solid #eef1f6; text-align: start;
  vertical-align: top; }
.fields-table thead th { color: #64748b; font-weight: 600; font-size: 0.8rem; }
.fields-table tbody th { color: #475569; font-weight: 500; width: 42%; }
.fields-table .empty { color: #cbd5e1; }
#chat a, .contact a { unicode-bidi: isolate; direction: ltr; }

/* Gradio forces direction:ltr on its own labels; in Hebrew mode they must be RTL (their Latin parts are
   isolated with FSI/PDI by shared.bidi.iso_text). */
html[dir="rtl"] [data-testid="block-label"], html[dir="rtl"] [data-testid="block-info"],
html[dir="rtl"] label, html[dir="rtl"] .label-wrap, html[dir="rtl"] .tab-nav button,
html[dir="rtl"] [role="tab"], html[dir="rtl"] button.lg { direction: rtl; }
/* File names in the samples gallery are Latin: keep them LTR in Hebrew mode ("283_ex1.pdf"). */
html[dir="rtl"] .gallery-item, html[dir="rtl"] .gallery-item * { direction: ltr; unicode-bidi: isolate; }
html[dir="rtl"] [data-testid="block-label"] { unicode-bidi: plaintext; }
/* Accordion: in Hebrew the arrow sits on the right (the start side), before the title. Collapsed it points
   left (toward the reading direction, Gradio's rotate(90deg)); open it points down. */
html[dir="rtl"] .label-wrap { justify-content: flex-start; gap: 10px; }
html[dir="rtl"] .label-wrap .icon { order: -1; }
/* Gradio pins the upload's clear (✕) button to the top-right corner, which in RTL is where the label sits:
   move it to the opposite corner so the label is never covered. */
html[dir="rtl"] #file-in .icon-button-wrapper.top-panel { right: auto !important; left: 6px !important; }

/* Narrow screens */
@media (max-width: 640px) {
  .app-header h1 { font-size: 1.3rem; }
}
"""


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value))


HMO_BADGE_CLASS = {"מכבי": "badge-maccabi", "מאוחדת": "badge-meuhedet", "כללית": "badge-clalit"}
TIER_BADGE_CLASS = {"זהב": "badge-gold", "כסף": "badge-silver", "ארד": "badge-bronze"}
HMO_EN = {"מכבי": "Maccabi", "מאוחדת": "Meuhedet", "כללית": "Clalit"}
TIER_EN = {"זהב": "Gold", "כסף": "Silver", "ארד": "Bronze"}


def badge(text: str, css_class: str = "badge-neutral") -> str:
    return f'<span class="badge {css_class}">{iso_html(text)}</span>'


def direction(lang: str) -> str:
    return "rtl" if lang == "he" else "ltr"


def header_html(title: str, subtitle: str, badges: str = "", lang: str = "he") -> str:
    return (f'<div class="app-header" dir="{direction(lang)}"><h1>{iso_html(title)}</h1><p>{iso_html(subtitle)}</p>'
            f'<div class="badges">{badges}</div></div>')
