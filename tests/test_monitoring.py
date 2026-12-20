"""Monitoring: GET /metrics (Prometheus), GET /v1/stats (JSON), retry counters, Part 1 run summary."""

import asyncio
from types import SimpleNamespace

import httpx
import openai

from part1.extractor import ExtractionResult, TokenUsage
from part1.pipeline import PipelineResult
from part1.schema import ExtractionResponse, Form283
from part1.validation import validate
from shared import retry
from shared.metrics import REGISTRY
from shared.pricing import estimate_cost_usd, price_key
from tests import test_part2_api as api
from tests.part2_fakes import completion, tool_results

FULL_PROFILE, chat = api.FULL_PROFILE, api.chat
kb_index, make_client = api.kb_index, api.make_client  # reuse the API tests' fixtures


def value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


# --- /metrics -----------------------------------------------------------------------------


def test_metrics_endpoint_serves_prometheus_text(make_client):
    client, _ = make_client()
    resp = client.get("/metrics")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/plain")
    for name in ("hmo_http_requests_total", "hmo_http_request_duration_seconds", "llm_calls_total",
                 "llm_tokens_total", "azure_retries_total", "collection_rejected_fields_total", "qa_answers_total"):
        assert f"# HELP {name}" in resp.text


def test_chat_turn_updates_request_llm_token_and_rejection_metrics(make_client):
    def script(req):
        if not tool_results(req):
            return completion(tool_calls=[("update_user_info", {**dict.fromkeys(FULL_PROFILE), "id_number": "123"})])
        return completion("ת.ז. צריכה 9 ספרות")

    before = {
        "req": value("hmo_http_requests_total", endpoint="/v1/chat", phase="collection", status="200"),
        "llm": value("llm_calls_total", operation="collection", outcome="ok"),
        "tok": value("llm_tokens_total", model="gpt-4o", kind="prompt"),
        "rej": value("collection_rejected_fields_total", field="id_number"),
        "lat": value("hmo_http_request_duration_seconds_count", endpoint="/v1/chat"),
    }
    client, _ = make_client(script)
    assert chat(client, message="ת.ז. 123").status_code == 200
    assert value("hmo_http_requests_total", endpoint="/v1/chat", phase="collection", status="200") == before["req"] + 1
    assert value("llm_calls_total", operation="collection", outcome="ok") == before["llm"] + 2
    assert value("llm_tokens_total", model="gpt-4o", kind="prompt") == before["tok"] + 20  # fake: 10 per call
    assert value("collection_rejected_fields_total", field="id_number") == before["rej"] + 1
    assert value("hmo_http_request_duration_seconds_count", endpoint="/v1/chat") == before["lat"] + 1


def test_qa_outcomes_routed_and_off_kb(make_client):
    def search(services):
        def script(req):
            if not tool_results(req):
                return completion(tool_calls=[("search_services", {
                    "query": "x", "categories": [], "services": services, "compare_tiers": False})])
            return completion("...")
        return script

    routed, off_kb = value("qa_answers_total", outcome="routed"), value("qa_answers_total", outcome="off_kb")
    client, _ = make_client(search(["סתימות"]))
    chat(client, phase="qa", message="סתימות?", user_profile=FULL_PROFILE, confirmed=True)
    client, _ = make_client(search([]))
    chat(client, phase="qa", message="פיזיותרפיה?", user_profile=FULL_PROFILE, confirmed=True)
    assert value("qa_answers_total", outcome="routed") == routed + 1
    assert value("qa_answers_total", outcome="off_kb") == off_kb + 1


def test_retries_and_failures_are_counted(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(retry.asyncio, "sleep", no_sleep)
    request = httpx.Request("POST", "https://azure.test")
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise openai.APIStatusError("busy", response=httpx.Response(429, request=request), body=None)
        return "ok"

    before = value("azure_retries_total", operation="qa", error_type="APIStatusError")
    asyncio.run(retry.with_retry(flaky, operation="qa:qa.v4", max_retries=4))
    assert value("azure_retries_total", operation="qa", error_type="APIStatusError") == before + 2


# --- /v1/stats ----------------------------------------------------------------------------


def test_stats_summary_counts_requests_errors_and_latency(make_client):
    from part2.backend import main

    def outage(req):
        raise openai.APIConnectionError(request=httpx.Request("POST", "https://azure.test"))

    start = main.STATS.snapshot()
    client, _ = make_client(lambda req: completion("שלום"))
    chat(client, message="שלום")
    client, _ = make_client(outage)
    assert chat(client, message="שלום").status_code == 503
    client.get("/metrics")  # ops endpoints are not counted as user traffic

    body = client.get("/v1/stats").json()
    assert set(body) >= {"uptime_s", "requests", "by_status", "error_rate", "latency_ms", "llm_calls", "tokens",
                         "azure_retries", "azure_failures", "collection_rejected_fields", "qa_answers"}
    assert body["requests"] == start["requests"] + 2
    assert body["by_status"].get("5xx", 0) == start["by_status"].get("5xx", 0) + 1
    assert 0 < body["error_rate"] <= 1
    assert body["latency_ms"]["p50"] is not None and body["latency_ms"]["p95"] >= body["latency_ms"]["p50"]


# --- Part 1 run summary -------------------------------------------------------------------


def test_cost_estimate_and_price_matching():
    assert price_key("gpt-4o-mini-2024-07-18") == "gpt-4o-mini" and price_key("gpt-4o-2024-11-20") == "gpt-4o"
    assert estimate_cost_usd("gpt-4o-2024-11-20", 5337, 268) == round((5337 * 2.5 + 268 * 10) / 1e6, 6)
    assert estimate_cost_usd("unknown-model", 1, 1) is None


def test_part1_summary_line_has_latency_tokens_cost_and_validation():
    form = Form283.empty()
    extraction = ExtractionResult(ExtractionResponse(form=form, uncertain_fields=[]), "gpt-4o", "gpt-4o-2024-11-20",
                                  "extract_283_system.v2+extract_283_user.v1", 2400, TokenUsage(5337, 268))
    result = PipelineResult(form, [], [], SimpleNamespace(), extraction, validate(form),
                            {"ocr": 4500, "llm": 2400, "total": 6900}, ocr_cached=False)
    line = result.summary_line("283_ex1.pdf")
    for part in ("283_ex1.pdf", "OCR 4500 ms", "LLM 2400 ms", "total 6900 ms", "tokens 5337/268", "~$0.0160",
                 "gpt-4o-2024-11-20", "validation:"):
        assert part in line, part
