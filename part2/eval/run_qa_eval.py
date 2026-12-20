"""Q&A evaluation for Part 2: routing, grounding, contacts, isolation, off-KB handling, profile changes.

    uv run python -m part2.eval.run_qa_eval [--runs 3] [--concurrency 6]

Runs every case in qa_cases.json through the real FastAPI app in-process (httpx ASGI transport,
real Azure OpenAI), holding session state client-side exactly like the frontend. Cases run
concurrently, which also exercises the stateless design.

Checks per turn (only those that apply):
* routing    - every expected catalog service is among the cited sources
* isolation  - every cited source has the user's current HMO, and the user's tier unless a
               tier comparison was asked
* facts      - the reply contains the main benefit figure(s) of each expected service/tier, taken
               from the KB: the numbers in the first clause of the benefit text, or the word "free"
               ("חינם") when that clause has no number. English answers are checked the same way.
* contact    - the reply contains the category's phone extension for the user's HMO
* off-KB     - no sources are cited, and the reply says the topic isn't covered
* phase/profile - for profile changes: expected phase and profile values after the turn
* urls_from_kb - every URL in the reply is a KB contact URL
* must_contain_any / must_not_contain - case-specific strings
A case passes when every check of every turn passes, in every run.
"""

import argparse
import asyncio
import json
import re
import statistics
import time
from collections import defaultdict
from pathlib import Path

import httpx

from part2.backend import main
from part2.backend.kb.index import KnowledgeIndex
from shared.azure_clients import make_openai_client
from shared.config import get_settings
from shared.logging import setup_logging
from shared.text import normalize_he

EVAL_DIR = Path(__file__).parent
CASES_FILE = EVAL_DIR / "qa_cases.json"
RESULTS_DIR = EVAL_DIR / "results"

NOT_COVERED = (
    "אינו כולל", "לא כולל", "אין לי מידע", "אין מידע", "אינו מופיע", "לא מופיע", "אינו מכסה", "לא מכוסה",
    "לא נמצא", "אינו נמצא", "אין בידי", "אינו זמין", "לא זמין", "אינם כוללים", "לא קיים", "אינו כלול", "לא כלול",
    "not include", "doesn't include", "does not include", "not cover", "doesn't cover", "does not cover",
    "no information", "not available", "isn't covered", "is not covered", "not covered", "don't have information",
    "do not have information", "outside", "not part of", "isn't included", "is not included", "unable to provide",
    "can't provide", "cannot provide",
)
FREE_WORDS = ("חינם", "free", "no cost", "no charge", "at no", "without charge", "fully covered")


def main_facts(benefit: str) -> list[str]:
    """Key figures of a benefit: numbers in its first clause, or 'free' if it has none."""
    first = benefit.split(",")[0]
    numbers = re.findall(r"\d+", first)
    return numbers if numbers else ["<free>"]


def has_fact(reply: str, fact: str) -> bool:
    if fact == "<free>":
        return any(w in reply.lower() for w in FREE_WORDS)
    return re.search(rf"(?<!\d){fact}(?!\d)", reply.replace(",", "")) is not None


def expected_for(index: KnowledgeIndex, service: str, hmo: str, tier: str) -> tuple[str, list[str], str]:
    chunk = next(c for c in index.chunks if c.service == service and c.hmo == hmo and c.tier == tier)
    contact = index.contact(chunk.category, hmo)
    return chunk.benefit, main_facts(chunk.benefit), contact.extension if contact else ""


URL_RE = re.compile(r"https?://[^\s)\]>]+")


def check_turn(turn: dict, body: dict, status: int, index: KnowledgeIndex, profile: dict) -> dict[str, bool]:
    checks: dict[str, bool] = {"http_ok": status == 200}
    if status != 200:
        return checks
    reply, sources = body["reply"], body["sources"]
    kb_urls = {c.url for cat in index.categories.values() for c in cat.contacts.values()}
    urls = [u.rstrip(".,") for u in URL_RE.findall(reply)]
    if urls:
        checks["urls_from_kb"] = all(u in kb_urls for u in urls)
    hmo, tier = profile["hmo"], profile["tier"]
    tiers = turn.get("tiers") or [tier]
    if "expect_phase" in turn:
        checks["phase"] = body["phase"] == turn["expect_phase"]
    if "expect_profile" in turn:
        checks["profile"] = all(body["user_profile"].get(k) == v for k, v in turn["expect_profile"].items())
    if turn.get("off_kb"):
        checks["off_kb_no_sources"] = sources == []
        checks["off_kb_says_not_covered"] = any(m in normalize_he(reply).lower() for m in NOT_COVERED)
    if sources:
        allowed_tiers = set(tiers) if turn.get("tiers") else {tier}
        checks["isolation"] = all(s["hmo"] == hmo and (s["tier"] in allowed_tiers or len(tiers) > 1) for s in sources)
    if turn.get("services"):
        cited = {(s["service"], s["tier"]) for s in sources}
        checks["routing"] = all((svc, t) in cited for svc in turn["services"] for t in tiers)
        facts_ok, contact_ok = True, True
        for svc in turn["services"]:
            for t in tiers:
                _, facts, ext = expected_for(index, svc, hmo, t)
                facts_ok &= all(has_fact(reply, f) for f in facts)
            contact_ok &= bool(ext) and re.search(rf"(שלוחה|extension|ext\.?)\s*{ext}(?!\d)", reply, re.I) is not None
        checks["facts"] = facts_ok
        checks["contact"] = contact_ok
    if turn.get("must_contain_any"):
        checks["must_contain"] = any(s in reply for s in turn["must_contain_any"])
    if turn.get("must_not_contain"):
        checks["must_not_contain"] = not any(s in reply for s in turn["must_not_contain"])
    return checks


async def run_case(client: httpx.AsyncClient, case: dict, defaults: dict, index: KnowledgeIndex, run: int) -> dict:
    profile = {**defaults, "hmo": case["hmo"], "tier": case["tier"]}
    state = {"phase": "qa", "confirmed": True, "user_profile": profile, "history": []}
    turns_out = []
    for n, turn in enumerate(case["turns"]):
        started = time.perf_counter()
        resp = await client.post("/v1/chat", json={**state, "message": turn["message"]},
                                 headers={"X-Request-ID": f"qa-eval-{case['id']}-r{run}-t{n}"})
        body = resp.json()
        latency = round((time.perf_counter() - started) * 1000)
        if resp.status_code == 200:
            state = {"phase": body["phase"], "confirmed": body["confirmed"], "user_profile": body["user_profile"],
                     "history": state["history"] + [{"role": "user", "content": turn["message"]},
                                                    {"role": "assistant", "content": body["reply"]}]}
        checks = check_turn(turn, body, resp.status_code, index, state["user_profile"])
        turns_out.append({
            "message": turn["message"], "reply": body.get("reply", body), "checks": checks, "latency_ms": latency,
            "sources": [(s["service"], s["hmo"], s["tier"]) for s in body.get("sources", [])],
            "tokens": body.get("usage", {}),
        })
    return {"id": case["id"], "kind": case["kind"], "lang": case["lang"], "run": run, "turns": turns_out,
            "passed": all(all(t["checks"].values()) for t in turns_out)}


async def run(runs: int, concurrency: int) -> Path:
    settings = get_settings()
    setup_logging("WARNING", settings.log_dir, filename="qa_eval.jsonl")
    spec = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    state = main.build_state(settings, make_openai_client(settings))
    index = await state.ensure_index()
    main.app.state.core = state
    semaphore = asyncio.Semaphore(concurrency)

    async def guarded(case, r):
        async with semaphore:
            result = await run_case(client, case, spec["default_profile"], index, r)
            print(f"{'PASS' if result['passed'] else 'FAIL'}  {case['id']:<24} run {r + 1}", flush=True)
            return result

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://qa-eval", timeout=180) as client:
        started = time.perf_counter()
        results = await asyncio.gather(*(guarded(c, r) for r in range(runs) for c in spec["cases"]))
        wall = time.perf_counter() - started
    await state.llm.client.close()

    summary = summarize(results, spec["cases"], runs, wall, settings.chat_model)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{stamp}.json"
    out.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    (RESULTS_DIR / "latest.md").write_text(render(summary, results, stamp), encoding="utf-8")
    return out


def summarize(results: list[dict], cases: list[dict], runs: int, wall: float, model: str) -> dict:
    check_totals: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        for t in r["turns"]:
            for name, ok in t["checks"].items():
                check_totals[name].append(ok)
    by_kind: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_kind[r["kind"]].append(r["passed"])
    per_case = {c["id"]: sum(r["passed"] for r in results if r["id"] == c["id"]) for c in cases}
    latencies = [t["latency_ms"] for r in results for t in r["turns"]]
    tokens = [t["tokens"].get("prompt_tokens", 0) + t["tokens"].get("completion_tokens", 0)
              for r in results for t in r["turns"]]
    return {
        "model": model, "cases": len(cases), "runs": runs, "turns": len(latencies),
        "case_pass_rate": round(100 * sum(r["passed"] for r in results) / len(results), 1),
        "cases_passing_every_run": sum(v == runs for v in per_case.values()),
        "per_case_passes": per_case,
        "by_kind": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_kind.items())},
        "checks": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(check_totals.items())},
        "latency_ms_p50": round(statistics.median(latencies)),
        "latency_ms_p95": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)]),
        "avg_tokens_per_turn": round(statistics.mean(tokens)), "wall_clock_s": round(wall, 1),
    }


def render(summary: dict, results: list[dict], stamp: str) -> str:
    s = summary
    lines = [
        f"# Part 2 Q&A evaluation ({stamp})", "",
        f"{s['cases']} cases ({s['turns'] // s['runs']} turns) × {s['runs']} runs, chat model `{s['model']}`. "
        f"Cases run concurrently through the real API (in-process ASGI, real Azure OpenAI). Expected figures and "
        "extensions come from the parsed KB.", "",
        f"**Case pass rate: {s['case_pass_rate']}%** · cases passing in every run: "
        f"{s['cases_passing_every_run']}/{s['cases']} · latency p50 {s['latency_ms_p50']} ms, "
        f"p95 {s['latency_ms_p95']} ms · ~{s['avg_tokens_per_turn']} tokens/turn · wall clock {s['wall_clock_s']} s",
        "", "## By case type", "", "| Type | Passed runs |", "|---|---|",
    ]
    lines += [f"| {k} | {v} |" for k, v in s["by_kind"].items()]
    lines += ["", "## By check (all turns, all runs)", "", "| Check | Passed |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in s["checks"].items()]
    lines += ["", "## Per case", "", "| Case | Passed runs |", "|---|---|"]
    lines += [f"| `{k}` | {v}/{s['runs']} |" for k, v in s["per_case_passes"].items()]
    failures = [(r, t) for r in results for t in r["turns"] if not all(t["checks"].values())]
    lines += ["", f"## Failed turns ({len(failures)})", ""]
    for r, t in failures:
        failed = [k for k, v in t["checks"].items() if not v]
        reply = str(t["reply"]).replace("\n", " ")[:260]
        lines += [f"- **{r['id']}** run {r['run'] + 1}: `{t['message']}` → failed {failed}; "
                  f"sources {t['sources']}", f"  > {reply}"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=3, help="6 hits the shared deployment's rate limit")
    args = parser.parse_args()
    path = asyncio.run(run(args.runs, args.concurrency))
    print(f"\nResults: {path}\nSummary: {RESULTS_DIR / 'latest.md'}")
