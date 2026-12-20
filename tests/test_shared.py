import asyncio
import json
import logging

import httpx
import openai
import pytest

from shared import retry
from shared.logging import JsonFormatter, mask_pii
from shared.prompts import load_prompt
from shared.text import contains_hebrew, digits_only, normalize_he

# --- Hebrew normalization -------------------------------------------------------------


def test_gershayim_and_geresh_unified():
    assert normalize_he("קופ״ח") == normalize_he('קופ"ח') == 'קופ"ח'
    assert normalize_he("צ׳ק") == "צ'ק"


def test_niqqud_and_bidi_marks_removed():
    assert normalize_he("שָׁלוֹם") == "שלום"
    assert normalize_he("\u200Fתל אביב\u200E") == "תל אביב"


def test_whitespace_collapsed_and_trimmed():
    assert normalize_he("  יד   שמאל \n") == "יד שמאל"


def test_hebrew_json_roundtrip_keeps_characters():
    data = {"שם": "טננהוים", "city": "אבן יהודה"}
    dumped = json.dumps(data, ensure_ascii=False)
    assert "טננהוים" in dumped and "\\u" not in dumped
    assert json.loads(dumped) == data


def test_helpers():
    assert digits_only("05-0247 4947") == "0502474947"
    assert contains_hebrew("abc יד") and not contains_hebrew("left hand")


# --- PII masking ----------------------------------------------------------------------


@pytest.mark.parametrize("raw", ["022456120", "8775245631", "0502474947"])
def test_mask_pii_hides_ids_and_phones(raw):
    masked = mask_pii(f"id={raw}")
    assert raw not in masked and masked.endswith(raw[-2:])


def test_mask_pii_leaves_short_numbers():
    assert mask_pii("latency_ms=1234 year=2022") == "latency_ms=1234 year=2022"


def test_json_formatter_masks_structured_fields():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "tool_call", None, None)
    record.fields = {"id_number": "022456120", "name": "שלמה"}
    line = JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["id_number"] == "*******20"
    assert payload["name"] == "שלמה"


# --- Retry ----------------------------------------------------------------------------


def _status_error(status: int, headers: dict[str, str] | None = None) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://example.test")
    response = httpx.Response(status, headers=headers or {}, request=request)
    return openai.APIStatusError("boom", response=response, body=None)


def test_retryable_classification():
    assert retry.is_retryable(_status_error(429))
    assert retry.is_retryable(_status_error(503))
    assert not retry.is_retryable(_status_error(400))
    assert not retry.is_retryable(ValueError("bad"))


def test_retry_after_header_is_honoured():
    assert retry.retry_after_seconds(_status_error(429, {"Retry-After": "3"})) == 3.0


def test_with_retry_recovers_from_transient_errors(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(retry.asyncio, "sleep", no_sleep)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _status_error(503)
        return "ok"

    assert asyncio.run(retry.with_retry(flaky, operation="t", max_retries=4)) == "ok"
    assert calls["n"] == 3


def test_with_retry_does_not_retry_client_errors(monkeypatch):
    calls = {"n": 0}

    async def bad_request():
        calls["n"] += 1
        raise _status_error(400)

    with pytest.raises(openai.APIStatusError):
        asyncio.run(retry.with_retry(bad_request, operation="t", max_retries=4))
    assert calls["n"] == 1


# --- Prompts --------------------------------------------------------------------------


def test_load_prompt_picks_latest_version_and_renders(tmp_path):
    (tmp_path / "qa.v1.md").write_text("old {{x}}", encoding="utf-8")
    (tmp_path / "qa.v2.md").write_text('new {{x}} {"json": 1}', encoding="utf-8")
    prompt = load_prompt(tmp_path, "qa")
    assert prompt.id == "qa.v2"
    assert prompt.render(x="שלום") == 'new שלום {"json": 1}'
    with pytest.raises(KeyError):
        prompt.render()


def test_atomic_write_replaces_whole_file_and_leaves_no_temp(tmp_path):
    from shared.text import atomic_write_bytes

    target = tmp_path / "sub" / "cache.bin"
    atomic_write_bytes(target, b"first")
    atomic_write_bytes(target, b"second")
    assert target.read_bytes() == b"second"
    assert [p.name for p in target.parent.iterdir()] == ["cache.bin"]
