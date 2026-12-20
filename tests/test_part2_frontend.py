"""Frontend logic with the backend mocked at the HTTP layer (httpx.MockTransport)."""

import ast
import copy
import json
from pathlib import Path

import httpx
import pytest

from part2.frontend import app as ui

REPLY = {
    "phase": "qa", "status": "answered", "confirmed": True, "reply": "40% הנחה על סתימות",
    "user_profile": {"first_name": "דנה", "last_name": "כהן", "id_number": "000000018", "gender": "נקבה", "age": 34,
                     "hmo": "כללית", "hmo_card_number": "987654321", "tier": "כסף"},
    "missing_fields": [], "language": "he",
    "sources": [{"category": "מרפאות שיניים", "service": "סתימות", "hmo": "כללית", "tier": "כסף",
                 "benefit": "40% הנחה", "score": 0.9}],
    "contacts": [{"category": "מרפאות שיניים", "hmo": "כללית", "phones": "2700* או 03-9766111 שלוחה 3",
                  "extension": "3", "url": "https://www.clalit.co.il/he/dental"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "llm_calls": 2}, "latency_ms": 1234, "request_id": "r1",
}


@pytest.fixture
def backend(monkeypatch):
    """Route the frontend's httpx calls to a handler; records every request body."""
    calls: list[dict] = []
    handler_box = {"handler": lambda req: httpx.Response(200, json=REPLY)}
    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        def handler(request: httpx.Request):
            calls.append({"body": json.loads(request.content), "headers": dict(request.headers)})
            return handler_box["handler"](request)
        return real_client(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(ui.httpx, "AsyncClient", fake_client)
    return calls, handler_box


async def test_send_posts_full_client_state_and_updates_it(backend):
    calls, _ = backend
    session = ui.new_session()
    session["history"] = [{"role": "user", "content": "שלום"}, {"role": "assistant", "content": "היי"}]
    original = copy.deepcopy(session)

    box, new_session, chat, profile = await ui.send("כמה הנחה על סתימות?", session)

    assert session == original  # the incoming state object is never mutated
    sent = calls[0]["body"]
    assert sent["history"] == original["history"] and sent["phase"] == "collection" and sent["confirmed"] is False
    assert calls[0]["headers"]["x-request-id"].startswith(session["session_id"])
    assert new_session["phase"] == "qa" and new_session["confirmed"] is True
    assert new_session["history"][-2:] == [{"role": "user", "content": "כמה הנחה על סתימות?"},
                                           {"role": "assistant", "content": "40% הנחה על סתימות"}]
    assert box == "" and "כללית" in profile and "1234 ms" in profile
    # Sources are inside the same bot message (not a separate bubble), as a collapsed expander.
    assert chat[-1].role == "assistant"
    assert chat[-1].content.startswith('<bdi dir="ltr" class="keep">40%</bdi> הנחה על סתימות')
    assert '<details class="sources"><summary>מקורות (1)</summary>' in chat[-1].content
    assert '<td><bdi dir="ltr" class="keep">40%</bdi> הנחה</td>' in chat[-1].content
    assert 'שלוחה <bdi dir="ltr" class="keep">3</bdi>' in chat[-1].content
    assert not any(m.metadata for m in chat)


async def test_backend_error_keeps_state_and_shows_localised_message(backend):
    _, handler_box = backend
    handler_box["handler"] = lambda req: httpx.Response(503, json={"error": {
        "code": "llm_unavailable", "message": "AI unavailable", "message_he": "השירות אינו זמין", "request_id": "x"}})
    session = ui.new_session()
    _, after, chat, _ = await ui.send("שלום", session)
    assert after["history"] == [] and after["phase"] == "collection"  # nothing committed; user can retry
    assert chat[-1].content == "⚠️ השירות אינו זמין"
    _, after_en, chat_en, _ = await ui.send("hello", session)
    assert chat_en[-1].content == "⚠️ AI unavailable"


async def test_unreachable_backend_is_reported(backend):
    _, handler_box = backend

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    handler_box["handler"] = refuse
    _, after, chat, _ = await ui.send("hello", ui.new_session())
    assert "unreachable" in chat[-1].content and after["history"] == []


async def test_empty_message_is_ignored(backend):
    calls, _ = backend
    _, after, _, _ = await ui.send("   ", ui.new_session())
    assert calls == [] and after["turns"] == []


def test_show_pending_echoes_message_without_touching_state():
    session = ui.new_session()
    box, pending, chat = ui.show_pending(" שלום ", session)
    assert (box, pending) == ("", "שלום") and chat[-1].content == "שלום" and session["turns"] == []


def test_start_over_returns_fresh_session_keeping_language():
    old = {**ui.new_session("en"), "history": [{"role": "user", "content": "hi"}]}
    session, chat, card, box = ui.start_over(old)
    assert session["phase"] == "collection" and session["history"] == [] and box == ""
    assert session["lang"] == "en" and session["session_id"] != old["session_id"]
    assert [m.content for m in chat] == [ui.TEXT["en"]["greeting"]] and "Collecting details" in card


def test_greeting_is_client_side_only(backend):
    calls, _ = backend
    session = ui.new_session()
    assert ui.render_chat(session)[0].content == ui.TEXT["he"]["greeting"]
    assert session["history"] == []  # never sent to the backend


async def test_language_toggle_switches_labels_but_not_conversation(backend):
    _, after, _, _ = await ui.send("כמה הנחה על סתימות?", ui.new_session())
    _, session, header, chat, card, box_update, button_update = ui.set_language("English", after)
    assert session["lang"] == "en" and session["history"] == after["history"]
    assert "HMO Services Assistant" in header and "Maccabi" in header
    assert "Your details" in card and "Clalit" in card and "Silver" in card  # values shown in English
    assert "<summary>Sources (1)</summary>" in chat["value"][-1].content
    assert chat["rtl"] is False  # English: bot left, user right
    assert box_update["placeholder"] == "Type a message…" and button_update["value"] == "Start over"
    _, he_session, he_header, he_chat, *_ = ui.set_language("עברית", session)
    assert he_session["lang"] == "he" and "עוזר שירותי קופות החולים" in he_header
    assert he_chat["rtl"] is True  # Hebrew: mirrored like WhatsApp, bot right, user left


def test_details_card_escapes_user_values():
    session = ui.new_session()
    session["user_profile"] = {"first_name": "<img src=x onerror=alert(1)>", "hmo": "כללית", "tier": "זהב"}
    card = ui.render_card(session)
    assert "<img" not in card and "&lt;img" in card
    assert 'badge-clalit' in card and 'badge-gold' in card


def test_frontend_imports_no_azure_sdk_or_secrets_config():
    tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m.startswith(("openai", "azure", "shared.config", "shared.azure_clients")) for m in imported)


async def test_long_conversations_send_a_recent_window_and_never_hit_the_backend_limit(backend):
    """Regression: the frontend used to send the full history; after 30 exchanges every request got a 422."""
    calls, _ = backend
    session = ui.new_session()
    session["history"] = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(70)]
    _, after, _, _ = await ui.send("עוד שאלה", session)
    sent = calls[0]["body"]["history"]
    assert len(sent) == ui.SEND_HISTORY_MESSAGES and sent[-1]["content"] == "m69"
    assert len(after["history"]) == 72  # the full conversation is still kept client-side


async def test_overlong_message_is_rejected_locally_with_a_clear_message(backend):
    calls, _ = backend
    _, after, chat, _ = await ui.send("א" * (ui.MAX_MESSAGE_CHARS + 1), ui.new_session())
    assert calls == [] and after["history"] == []
    assert "ארוכה מדי" in chat[-1].content



def test_reply_isolation_keeps_markdown_and_links_intact():
    reply = ("במסלול כסף: **40% הנחה**. תור: 2700* או 03-9766111 שלוחה 3, או "
             "[מרפאות שיניים](https://www.clalit.co.il/he/dental). התקשרו ל-3555*")
    out = ui.isolate_reply(reply)
    assert "**40% הנחה**" in out                                    # bold untouched
    assert "[מרפאות שיניים](https://www.clalit.co.il/he/dental)" in out  # link and URL untouched
    for token in ("2700*", "03-9766111", "3"):
        assert f'<bdi dir="ltr" class="keep">{token}</bdi>' in out
    assert '<span class="keep">ל-<bdi dir="ltr" class="keep">3555*</bdi></span>' in out  # prefix glued


def test_sources_and_contacts_isolate_phone_numbers():
    turn = {"sources": REPLY["sources"], "contacts": REPLY["contacts"]}
    out = ui._sources_html(turn, "he")
    assert '<bdi dir="ltr" class="keep">2700*</bdi>' in out and '<bdi dir="ltr" class="keep">03-9766111</bdi>' in out
    assert '<bdi dir="ltr" class="keep">40%</bdi>' in out
