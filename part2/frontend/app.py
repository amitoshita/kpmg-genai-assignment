"""Gradio frontend for the HMO chatbot. It holds ALL session state and talks only to the backend.

    uv run python -m part2.frontend.app      # http://localhost:7861 (backend must be running)

State lives in a per-browser-session `gr.State`: phase, user profile, confirmed flag, the
message history sent to the backend, and per-turn display data (sources, request id, latency).
The frontend has no Azure credentials or SDKs. It knows one setting, BACKEND_URL.
"""

import os

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")  # no telemetry from an app handling PII

import copy
import logging
import uuid
from typing import Any

import gradio as gr
import httpx
from dotenv import load_dotenv
from gradio import ChatMessage

from shared.text import contains_hebrew

load_dotenv()
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
REQUEST_TIMEOUT_S = 120
logger = logging.getLogger(__name__)

FIELD_LABELS = {
    "first_name": ("שם פרטי", "First name"), "last_name": ("שם משפחה", "Last name"),
    "id_number": ("תעודת זהות", "ID number"), "gender": ("מגדר", "Gender"), "age": ("גיל", "Age"),
    "hmo": ("קופת חולים", "Health fund"), "hmo_card_number": ("מספר כרטיס", "HMO card no."),
    "tier": ("מסלול", "Tier"),
}
PHASE_LABELS = {
    "collecting": "🟡 Collecting details · איסוף פרטים",
    "awaiting_confirmation": "🟠 Waiting for confirmation · ממתין לאישור",
    "confirmed": "🟢 Q&A · שאלות ותשובות",
    "answered": "🟢 Q&A · שאלות ותשובות",
}

CSS = """
/* Per-paragraph direction: each paragraph takes the direction of its first strong character,
   so Hebrew lines render RTL and English lines LTR, even inside one message. */
#chat .message-content, #chat .message-content * { unicode-bidi: plaintext; text-align: start; }
#profile table td, #profile table th { unicode-bidi: plaintext; }
"""


def new_session() -> dict[str, Any]:
    return {
        "session_id": uuid.uuid4().hex[:8],
        "phase": "collection",
        "status": "collecting",
        "confirmed": False,
        "user_profile": {},
        "missing_fields": list(FIELD_LABELS),
        "history": [],  # what the backend sees: [{"role", "content"}]
        "turns": [],  # what the UI renders: user text, reply, sources, errors, request id, latency
    }


# --- rendering (pure functions of the client-held state) ----------------------------------


def _sources_markdown(turn: dict[str, Any]) -> str:
    rows = ["| Category | Service | Fund | Tier | Benefit (verbatim) |", "|---|---|---|---|---|"]
    for s in turn["sources"]:
        rows.append(f"| {s['category']} | {s['service']} | {s['hmo']} | {s['tier']} | {s['benefit']} |")
    for c in turn.get("contacts", []):
        rows.append(f"\n📞 **{c['category']} · {c['hmo']}**: {c['phones']} · {c['url']}")
    return "\n".join(rows)


def render_chat(session: dict[str, Any]) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    for turn in session["turns"]:
        messages.append(ChatMessage(role="user", content=turn["user"]))
        if turn.get("error"):
            messages.append(ChatMessage(role="assistant", content=f"⚠️ {turn['error']}"))
            continue
        messages.append(ChatMessage(role="assistant", content=turn["reply"]))
        if turn.get("sources"):
            title = f"📚 Sources · מקורות ({len(turn['sources'])})"
            messages.append(ChatMessage(role="assistant", content=_sources_markdown(turn),
                                        metadata={"title": title, "status": "done"}))
    return messages


def render_profile(session: dict[str, Any]) -> str:
    profile = session["user_profile"]
    lines = [f"### {PHASE_LABELS.get(session['status'], session['status'])}", ""]
    for field, (he, en) in FIELD_LABELS.items():
        value = profile.get(field)
        filled = value not in (None, "")
        lines.append(f"- {'✅' if filled else '⬜'} **{en} · {he}:** {value if filled else '—'}")
    if session["confirmed"]:
        lines.append("\n**Details confirmed.** Ask about dental care, optometry, pregnancy, communication clinics, "
                     "complementary medicine or health workshops.")
    turns = len(session["turns"])
    last = session["turns"][-1] if turns else None
    if last:
        lines.append(f"\n<sub>session `{session['session_id']}` · turn {turns} · request `{last['request_id']}`"
                     f"{f' · {last["latency_ms"]} ms' if last.get('latency_ms') else ''}</sub>")
    return "\n".join(lines)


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
        return "", session, render_chat(session), render_profile(session)
    session = copy.deepcopy(session)  # never mutate the incoming state in place
    payload = {
        "phase": session["phase"], "message": message, "user_profile": session["user_profile"],
        "history": session["history"], "confirmed": session["confirmed"],
    }
    request_id = f"{session['session_id']}-{len(session['turns']) + 1}"
    hebrew = contains_hebrew(message)
    response: httpx.Response | None = None
    try:
        async with httpx.AsyncClient(base_url=BACKEND_URL, timeout=REQUEST_TIMEOUT_S) as client:
            response = await client.post("/v1/chat", json=payload, headers={"X-Request-ID": request_id})
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError):
        # Keep the state unchanged so the user can simply retry; show the error in the chat only.
        session["turns"].append({"user": message, "error": _error_text(response, hebrew), "request_id": request_id})
        return "", session, render_chat(session), render_profile(session)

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
    return "", session, render_chat(session), render_profile(session)


def show_pending(message: str, session: dict[str, Any]):
    """Step 1 of a turn: echo the user's message immediately (display only; state is unchanged)."""
    message = (message or "").strip()
    if not message:
        return gr.update(), message, render_chat(session)
    pending = render_chat(session) + [ChatMessage(role="user", content=message)]  # Gradio shows its own spinner
    return "", message, pending


def start_over():
    session = new_session()
    return session, render_chat(session), render_profile(session), ""


# --- layout ---------------------------------------------------------------------------


def build_app() -> gr.Blocks:
    with gr.Blocks(title="HMO Services Assistant") as demo:
        session = gr.State(new_session)
        pending_message = gr.State("")
        gr.Markdown(
            "# HMO Services Assistant · עוזר שירותי קופות החולים\n"
            "Answers about dental care, optometry, pregnancy, communication clinics, complementary medicine and "
            "health workshops for **מכבי · מאוחדת · כללית**, based on your fund and membership tier. "
            "Write in Hebrew or English. Start by saying hello · התחילו בכתיבת שלום."
        )
        with gr.Row():
            with gr.Column(scale=3):
                chatbot = gr.Chatbot(elem_id="chat", height=560, label="Chat", render_markdown=True,
                                     group_consecutive_messages=False)
                with gr.Row():
                    box = gr.Textbox(placeholder="Type a message… · הקלידו הודעה…", show_label=False, scale=5,
                                     autofocus=True, submit_btn=True)
            with gr.Column(scale=1, min_width=280):
                gr.Markdown("## Your details · הפרטים שלך")
                profile_md = gr.Markdown(elem_id="profile")
                reset_btn = gr.Button("🔄 Start over · התחלה מחדש", variant="secondary")
                gr.Markdown(
                    "<sub>All session state is kept in this browser tab and sent with each message. The server "
                    "stores nothing between messages.</sub>"
                )

        demo.load(lambda s: (render_chat(s), render_profile(s)), inputs=session, outputs=[chatbot, profile_md])
        box.submit(show_pending, inputs=[box, session], outputs=[box, pending_message, chatbot]).then(
            send, inputs=[pending_message, session], outputs=[pending_message, session, chatbot, profile_md],
        )
        reset_btn.click(start_over, outputs=[session, chatbot, profile_md, box])
    return demo


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    port = int(os.getenv("FRONTEND_PORT", "7861"))
    build_app().queue(default_concurrency_limit=32).launch(server_name="127.0.0.1", server_port=port, css=CSS)


if __name__ == "__main__":
    main()
