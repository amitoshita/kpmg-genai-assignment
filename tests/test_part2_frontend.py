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
    titles = [m.metadata.get("title") for m in chat if m.metadata]
    assert titles == ["📚 Sources · מקורות (1)"]  # sources expander under the answer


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


def test_start_over_returns_fresh_session():
    session, chat, profile, box = ui.start_over()
    assert session["phase"] == "collection" and session["history"] == [] and chat == [] and box == ""
    assert "Collecting details" in profile


def test_frontend_imports_no_azure_sdk_or_secrets_config():
    tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m.startswith(("openai", "azure", "shared.config", "shared.azure_clients")) for m in imported)
