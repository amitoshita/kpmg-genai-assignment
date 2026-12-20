"""Gradio frontend for the HMO chatbot. It holds ALL session state and talks only to the backend.

    uv run python -m part2.frontend.app      # http://localhost:7861 (backend must be running)

State lives in a per-browser-session `gr.State`: UI language, phase, user profile, confirmed
flag, the message history sent to the backend, and per-turn display data (sources, request id,
latency). The frontend has no Azure credentials or SDKs. It knows one setting, BACKEND_URL.

Refreshing the page starts a new session on purpose: the profile holds an ID number and an HMO
card number, so nothing is persisted on the device (see README, "Assumptions & limitations").
"""

import os

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")  # no telemetry from an app handling PII

import copy
import html
import logging
import re
import uuid
from pathlib import Path
from typing import Any

import gradio as gr
import httpx
from dotenv import load_dotenv
from gradio import ChatMessage

from shared.bidi import bdi, iso_html, keep
from shared.text import contains_hebrew
from shared.ui import (
    CSS,
    HEAD,
    HMO_BADGE_CLASS,
    HMO_EN,
    LANG_CHOICES,
    SET_DIRECTION_JS,
    THEME,
    TIER_BADGE_CLASS,
    TIER_EN,
    badge,
    direction,
    esc,
    header_html,
)

load_dotenv()
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
REQUEST_TIMEOUT_S = 120
# The backend accepts at most 60 history messages and only uses the most recent ones. Send a recent
# window so long conversations never hit the limit; the full history stays here for display.
SEND_HISTORY_MESSAGES = 40
MAX_MESSAGE_CHARS = 2000
ASSETS = Path(__file__).parent / "assets"
logger = logging.getLogger(__name__)

FIELDS = ("first_name", "last_name", "id_number", "gender", "age", "hmo", "hmo_card_number", "tier")
GENDER_EN = {"זכר": "Male", "נקבה": "Female", "אחר": "Other"}

TEXT: dict[str, dict[str, Any]] = {
    "he": {
        "title": "עוזר שירותי קופות החולים",
        "subtitle": "תשובות על שיניים, אופטומטריה, הריון, מרפאות תקשורת, רפואה משלימה וסדנאות בריאות, "
                    "לפי הקופה והמסלול שלכם.",
        "greeting": "שלום! כאן העוזר הדיגיטלי לשירותי קופות החולים 👋\n\nכדי שהתשובות יתאימו לקופה ולמסלול שלכם, "
                    "שלחו בבקשה: שם פרטי ושם משפחה, מספר תעודת זהות (9 ספרות), מגדר, גיל, קופת חולים "
                    "(מכבי / מאוחדת / כללית), מספר כרטיס קופה (9 ספרות) ומסלול (זהב / כסף / ארד).\n\n"
                    "אפשר לכתוב הכול בהודעה אחת, בעברית או באנגלית.",
        "placeholder": "כתבו הודעה…",
        "start_over": "התחלה מחדש",
        "details": "הפרטים שלכם",
        "phases": {"collecting": "איסוף פרטים", "awaiting_confirmation": "ממתין לאישור", "qa": "שאלות ותשובות"},
        "fields": {"first_name": "שם פרטי", "last_name": "שם משפחה", "id_number": "תעודת זהות", "gender": "מגדר",
                   "age": "גיל", "hmo": "קופת חולים", "hmo_card_number": "מספר כרטיס", "tier": "מסלול"},
        "confirmed_note": "הפרטים אושרו. אפשר לשאול על שירותים.",
        "privacy": "הפרטים נשמרים רק בלשונית הזו ונשלחים עם כל הודעה. השרת לא שומר דבר בין הודעות.",
        "debug": "פרטים טכניים",
        "sources": "מקורות",
        "source_cols": ("קטגוריה", "שירות", "קופה", "מסלול", "הטבה (ציטוט)"),
        "hmos": "מכבי · מאוחדת · כללית",
    },
    "en": {
        "title": "HMO Services Assistant",
        "subtitle": "Answers about dental care, optometry, pregnancy, communication clinics, complementary medicine "
                    "and health workshops, for your health fund and membership tier.",
        "greeting": "Hi! I'm the digital assistant for Israeli health-fund services 👋\n\nSo my answers match your "
                    "fund and tier, please send: your first and last name, ID number (9 digits), gender, age, health "
                    "fund (Maccabi / Meuhedet / Clalit), HMO card number (9 digits) and membership tier "
                    "(Gold / Silver / Bronze).\n\nYou can send everything in one message, in Hebrew or English.",
        "placeholder": "Type a message…",
        "start_over": "Start over",
        "details": "Your details",
        "phases": {"collecting": "Collecting details", "awaiting_confirmation": "Awaiting confirmation",
                   "qa": "Q&A"},
        "fields": {"first_name": "First name", "last_name": "Last name", "id_number": "ID number",
                   "gender": "Gender", "age": "Age", "hmo": "Health fund", "hmo_card_number": "HMO card no.",
                   "tier": "Tier"},
        "confirmed_note": "Details confirmed. Ask about any service.",
        "privacy": "Your details stay in this browser tab and are sent with each message. "
                   "The server stores nothing between messages.",
        "debug": "Technical details",
        "sources": "Sources",
        "source_cols": ("Category", "Service", "Fund", "Tier", "Benefit (verbatim)"),
        "hmos": "Maccabi · Meuhedet · Clalit",
    },
}
PILL_CLASS = {"collecting": "pill-collecting", "awaiting_confirmation": "pill-confirm", "qa": "pill-qa"}


def new_session(lang: str = "he") -> dict[str, Any]:
    return {
        "session_id": uuid.uuid4().hex[:8],
        "lang": lang,
        "phase": "collection",
        "status": "collecting",
        "confirmed": False,
        "user_profile": {},
        "missing_fields": list(FIELDS),
        "history": [],  # what the backend sees: [{"role", "content"}]
        "turns": [],  # what the UI renders: user text, reply, sources, errors, request id, latency
    }


# --- rendering (pure functions of the client-held state) ----------------------------------


def _display_value(field: str, value: Any, lang: str) -> str:
    if lang == "en":
        mapping = {"hmo": HMO_EN, "tier": TIER_EN, "gender": GENDER_EN}.get(field, {})
        return mapping.get(value, str(value))
    return str(value)


SOURCE_KEYS = ("category", "service", "hmo", "tier", "benefit")


def _sources_html(turn: dict[str, Any], lang: str) -> str:
    t = TEXT[lang]
    head = "".join(f"<th>{iso_html(c)}</th>" for c in t["source_cols"])
    rows = "".join(
        "<tr>" + "".join(f"<td>{iso_html(src[k])}</td>" for k in SOURCE_KEYS) + "</tr>"
        for src in turn["sources"]
    )
    contacts = "".join(
        f'<div class="contact">📞 {iso_html(c["category"])} · {iso_html(c["hmo"])}: {iso_html(c["phones"])} · '
        f'<a href="{html.escape(c["url"])}" target="_blank" rel="noopener">{html.escape(c["url"])}</a></div>'
        for c in turn.get("contacts", [])
    )
    return (f'<details class="sources"><summary>{iso_html(t["sources"])} ({len(turn["sources"])})</summary>'
            f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>{contacts}</details>")


# Markdown-safe isolation for LLM replies: only number/phone tokens become LTR islands (with a hyphenated
# Hebrew prefix like "ל-" kept on the same line); links, URLs and code are left untouched.
_SKIP = re.compile(r"\[[^\]]*\]\([^)]*\)|https?://\S+|`[^`]*`")
_NUMBER_TOKEN = re.compile(
    r"(?<![\w*/.:=])((?:[\u05D0-\u05EA]{1,2}-)?)(\d+(?:[-/.,:]\d+)*(?:\*(?!\*)|%)?)(?![\w/])"
)


def isolate_reply(markdown: str) -> str:
    def fix(segment: str) -> str:
        def wrap(m: re.Match[str]) -> str:
            island = f'<bdi dir="ltr" class="keep">{m.group(2)}</bdi>'
            return keep(m.group(1) + island) if m.group(1) else island
        return _NUMBER_TOKEN.sub(wrap, segment)

    out, pos = [], 0
    for m in _SKIP.finditer(markdown):
        out.append(fix(markdown[pos:m.start()]))
        out.append(m.group())
        pos = m.end()
    out.append(fix(markdown[pos:]))
    return "".join(out)


def render_chat(session: dict[str, Any]) -> list[ChatMessage]:
    lang = session["lang"]
    messages = [ChatMessage(role="assistant", content=TEXT[lang]["greeting"])]  # client-side only, never sent
    for turn in session["turns"]:
        messages.append(ChatMessage(role="user", content=turn["user"]))
        if turn.get("error"):
            messages.append(ChatMessage(role="assistant", content=f"⚠️ {turn['error']}"))
            continue
        content = isolate_reply(turn["reply"])
        if turn.get("sources"):
            content += "\n\n" + _sources_html(turn, lang)  # sources live inside the same bot message
        messages.append(ChatMessage(role="assistant", content=content))
    return messages


def _phase_key(session: dict[str, Any]) -> str:
    if session["confirmed"]:
        return "qa"
    return session["status"] if session["status"] in PILL_CLASS else "collecting"


def render_card(session: dict[str, Any]) -> str:
    lang, t, profile = session["lang"], TEXT[session["lang"]], session["user_profile"]
    phase = _phase_key(session)
    badges = ""
    for field, classes in (("hmo", HMO_BADGE_CLASS), ("tier", TIER_BADGE_CLASS)):
        if profile.get(field):
            badges += badge(_display_value(field, profile[field], lang), classes.get(profile[field], "badge-neutral"))
    items = []
    for field in FIELDS:
        value = profile.get(field)
        filled = value not in (None, "")
        shown = bdi(_display_value(field, value, lang)) if filled else '<span class="empty">—</span>'
        items.append(f'<li><span class="label">{"✅" if filled else "⬜"} {iso_html(t["fields"][field])}</span>'
                     f'<span class="value">{shown}</span></li>')
    note = ""
    if session["confirmed"]:
        note = f'<p class="muted" style="margin-top:10px">{iso_html(t["confirmed_note"])}</p>'
    last = session["turns"][-1] if session["turns"] else {}
    request = ""
    if last:
        latency = f" · {last['latency_ms']} ms" if last.get("latency_ms") else ""
        request = f' · request <code>{esc(last.get("request_id", ""))}</code>{latency}'
    debug = (f'<details class="debug"><summary>{iso_html(t["debug"])}</summary><div class="muted" dir="ltr">'
             f'session <code>{esc(session["session_id"])}</code> · turn {len(session["turns"])}{request}'
             "</div></details>")
    pill = f'<span class="pill {PILL_CLASS[phase]}">{iso_html(t["phases"][phase])}</span>'
    return (f'<div class="card" dir="{direction(lang)}"><h3>{iso_html(t["details"])}</h3>'
            f'<div class="badges">{pill}{badges}</div>'
            f'<ul class="field-list">{"".join(items)}</ul>{note}'
            f'<p class="muted" style="margin-top:12px">{iso_html(t["privacy"])}</p>{debug}</div>')


def render_header(lang: str) -> str:
    t = TEXT[lang]
    classes = ("badge-maccabi", "badge-meuhedet", "badge-clalit")
    badges = "".join(badge(n, c) for n, c in zip(t["hmos"].split(" · "), classes, strict=True))
    return header_html(t["title"], t["subtitle"], badges, lang)


# --- backend call -------------------------------------------------------------------------


def _error_text(response: httpx.Response | None, hebrew: bool) -> str:
    if response is None:
        return ("השרת אינו זמין כרגע. ודאו שה-backend פועל ונסו שוב." if hebrew
                else "The chatbot service is unreachable. Make sure the backend is running and try again.")
    try:
        error = response.json()["error"]
        return error["message_he"] if hebrew else error["message"]
    except (ValueError, KeyError, TypeError):
        return "שגיאה לא צפויה. נסו שוב." if hebrew else "Unexpected error. Please try again."


async def send(message: str, session: dict[str, Any]):
    message = (message or "").strip()
    if not message:
        return "", session, render_chat(session), render_card(session)
    session = copy.deepcopy(session)  # never mutate the incoming state in place
    hebrew = contains_hebrew(message)
    if len(message) > MAX_MESSAGE_CHARS:
        error = (f"ההודעה ארוכה מדי ({len(message)} תווים). אפשר לשלוח עד {MAX_MESSAGE_CHARS} תווים." if hebrew
                 else f"The message is too long ({len(message)} characters). The limit is {MAX_MESSAGE_CHARS}.")
        session["turns"].append({"user": message[:300] + "…", "error": error, "request_id": ""})
        return "", session, render_chat(session), render_card(session)
    payload = {
        "phase": session["phase"], "message": message, "user_profile": session["user_profile"],
        "history": session["history"][-SEND_HISTORY_MESSAGES:], "confirmed": session["confirmed"],
    }
    request_id = f"{session['session_id']}-{len(session['turns']) + 1}"
    response: httpx.Response | None = None
    try:
        async with httpx.AsyncClient(base_url=BACKEND_URL, timeout=REQUEST_TIMEOUT_S) as client:
            response = await client.post("/v1/chat", json=payload, headers={"X-Request-ID": request_id})
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError):
        # Keep the state unchanged so the user can simply retry; show the error in the chat only.
        session["turns"].append({"user": message, "error": _error_text(response, hebrew), "request_id": request_id})
        return "", session, render_chat(session), render_card(session)

    session.update(
        phase=body["phase"], status=body["status"], confirmed=body["confirmed"],
        user_profile=body["user_profile"], missing_fields=body["missing_fields"],
    )
    session["history"] = session["history"] + [
        {"role": "user", "content": message}, {"role": "assistant", "content": body["reply"]},
    ]
    session["turns"].append({
        "user": message, "reply": body["reply"], "language": body["language"], "sources": body["sources"],
        "contacts": body["contacts"], "request_id": body["request_id"], "latency_ms": body["latency_ms"],
    })
    return "", session, render_chat(session), render_card(session)


def show_pending(message: str, session: dict[str, Any]):
    """Step 1 of a turn: echo the user's message immediately (display only; state is unchanged)."""
    message = (message or "").strip()
    if not message:
        return gr.update(), message, render_chat(session)
    return "", message, render_chat(session) + [ChatMessage(role="user", content=message)]


def start_over(session: dict[str, Any] | None = None):
    fresh = new_session(session["lang"] if session else "he")  # keep the chosen UI language
    return fresh, render_chat(fresh), render_card(fresh), ""


def set_language(choice: str, session: dict[str, Any]):
    session = {**session, "lang": "he" if choice == LANG_CHOICES[0] else "en"}
    t = TEXT[session["lang"]]
    chat = gr.update(value=render_chat(session), rtl=session["lang"] == "he")  # mirror bubble sides
    return (choice, session, render_header(session["lang"]), chat, render_card(session),
            gr.update(placeholder=t["placeholder"]), gr.update(value=t["start_over"]))


# --- layout ---------------------------------------------------------------------------


def build_app() -> gr.Blocks:
    t = TEXT["he"]
    with gr.Blocks(title="HMO Services Assistant") as demo:
        session = gr.State(new_session)
        pending_message = gr.State("")
        with gr.Row(elem_id="lang-row"):
            lang = gr.Radio(LANG_CHOICES, value=LANG_CHOICES[0], show_label=False, container=False, scale=0,
                            min_width=190, elem_id="lang-toggle")
        header = gr.HTML(render_header("he"))
        with gr.Row(equal_height=False):
            with gr.Column(scale=3, min_width=340):
                chatbot = gr.Chatbot(
                    elem_id="chat", height=600, show_label=False, render_markdown=True, buttons=[],
                    group_consecutive_messages=False, layout="bubble", rtl=True,
                    avatar_images=(str(ASSETS / "user.svg"), str(ASSETS / "bot.svg")),
                )
                box = gr.Textbox(placeholder=t["placeholder"], show_label=False, autofocus=True, submit_btn=True,
                                 lines=1, max_lines=4)
            with gr.Column(scale=1, min_width=300):
                card = gr.HTML()
                reset_btn = gr.Button(t["start_over"], variant="secondary", size="md")

        demo.load(lambda s: (render_chat(s), render_card(s)), inputs=session, outputs=[chatbot, card])
        box.submit(show_pending, inputs=[box, session], outputs=[box, pending_message, chatbot]).then(
            send, inputs=[pending_message, session], outputs=[pending_message, session, chatbot, card],
        )
        reset_btn.click(start_over, inputs=session, outputs=[session, chatbot, card, box])
        lang.change(set_language, inputs=[lang, session],
                    outputs=[lang, session, header, chatbot, card, box, reset_btn], js=SET_DIRECTION_JS)
    return demo


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    port = int(os.getenv("FRONTEND_PORT", "7861"))
    build_app().queue(default_concurrency_limit=32).launch(
        server_name=os.getenv("SERVER_HOST", "127.0.0.1"), server_port=port, theme=THEME, css=CSS, head=HEAD,
        allowed_paths=[str(ASSETS)],
    )


if __name__ == "__main__":
    main()
