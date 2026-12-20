"""Evaluation harness for Part 1: per-field accuracy against hand-labelled ground truth.

    uv run python -m part1.eval.run_eval --models gpt-4o gpt-4o-mini --runs 3 [--allow-draft]

For each model x document x run it executes the full pipeline (OCR is cached by file hash, so
repeated runs measure the LLM step) and compares every leaf field with the ground truth:

* exact   - equal after Hebrew normalisation (and digits-only for numeric fields)
* lenient - exact, or for long free-text fields a fuzzy ratio >= 90 (punctuation/spacing noise)

Errors are split into missed (truth non-empty, predicted ""), hallucinated (truth "", predicted
non-empty) and wrong. Robustness variants (ex1 as JPG / rotated JPG) are scored against ex1's
ground truth. Results: part1/eval/results/<timestamp>.json (everything) and latest.md (tables).
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from part1.eval.variants import VARIANTS, make_variant
from part1.pipeline import ExtractionPipeline
from part1.schema import leaf_paths
from shared.azure_clients import Deployments, make_document_intelligence_client, make_openai_client
from shared.config import REPO_ROOT, get_settings
from shared.logging import setup_logging
from shared.text import digits_only, normalize_he

EVAL_DIR = Path(__file__).parent
GT_DIR = EVAL_DIR / "ground_truth"
RESULTS_DIR = EVAL_DIR / "results"

NUMERIC_FIELDS = {
    "idNumber", "landlinePhone", "mobilePhone", "address.houseNumber", "address.entrance", "address.apartment",
    "address.postalCode", "address.poBox",
} | {f"{d}.{p}" for d in ("dateOfBirth", "dateOfInjury", "formFillingDate", "formReceiptDateAtClinic")
     for p in ("day", "month", "year")}
FREE_TEXT_FIELDS = {"jobType", "accidentAddress", "accidentDescription", "injuredBodyPart"}
FUZZY_THRESHOLD = 90

# USD per 1M tokens (input, output). List-price assumption for Azure OpenAI global deployments;
# update to your contract prices. Used only for the relative cost comparison.
PRICES = {"gpt-4o": (2.50, 10.00), "gpt-4o-mini": (0.15, 0.60)}


@dataclass(frozen=True)
class EvalDoc:
    name: str
    data: bytes
    truth: dict[str, str]  # flattened
    kind: str  # "original" (Hebrew sample), "english" (English-filled), or "robustness" (JPG/rotated variant)


def compare(path: str, truth: str, pred: str) -> tuple[bool, bool, str]:
    """(exact, lenient, outcome) where outcome in correct / missed / hallucinated / wrong."""
    if path in NUMERIC_FIELDS:
        t, p = digits_only(truth), digits_only(pred)
    else:
        t, p = normalize_he(truth), normalize_he(pred)
    exact = t == p
    lenient = exact or (path in FREE_TEXT_FIELDS and bool(t) and bool(p) and fuzz.ratio(t, p) >= FUZZY_THRESHOLD)
    if lenient:
        outcome = "correct"
    elif t and not p:
        outcome = "missed"
    elif p and not t:
        outcome = "hallucinated"
    else:
        outcome = "wrong"
    return exact, lenient, outcome


def load_docs(include_variants: bool, allow_draft: bool) -> tuple[list[EvalDoc], list[str]]:
    """Documents to evaluate, plus the names of those whose labels are unreviewed drafts.

    Unreviewed ground truth is never mixed in silently: such documents are skipped, or included
    with --allow-draft and listed as DRAFT in the results.
    """
    manifest = json.loads((GT_DIR / "manifest.json").read_text(encoding="utf-8"))
    unreviewed = [name for name, d in manifest["documents"].items() if not d["reviewed"]]
    if unreviewed and not allow_draft:
        print(f"Skipping unreviewed ground truth: {', '.join(unreviewed)} (review it per ground_truth/REVIEW.md "
              "and set reviewed=true, or pass --allow-draft).")
    docs, sources = [], {}
    for name, d in manifest["documents"].items():
        if name in unreviewed and not allow_draft:
            continue
        truth = leaf_paths(json.loads((GT_DIR / d["ground_truth"]).read_text(encoding="utf-8")))
        data = (REPO_ROOT / d["source"]).read_bytes()
        sources[name] = (data, truth)
        docs.append(EvalDoc(name, data, truth, d.get("kind", "original")))
    if not docs:
        sys.exit("No reviewed ground truth to evaluate.")
    if include_variants:
        by_name = {v.name: v for v in VARIANTS}
        for name, v in manifest["variants"].items():
            if v["base"] not in sources:
                continue
            base_data, truth = sources[v["base"]]
            docs.append(EvalDoc(name, make_variant(base_data, by_name[v["variant"]]), truth, "robustness"))
    drafts = [n for n in unreviewed if n in sources]
    return docs, drafts


def _pct(num: int, den: int) -> float:
    return round(100 * num / den, 1) if den else 0.0


async def run(models: list[str], runs: int, include_variants: bool, allow_draft: bool) -> Path:
    settings = get_settings()
    setup_logging("WARNING", settings.log_dir, filename="eval.jsonl")
    docs, draft = load_docs(include_variants, allow_draft)
    deployments = Deployments.from_settings(settings)
    deployment_of = {"gpt-4o": deployments.gpt4o, "gpt-4o-mini": deployments.gpt4o_mini}
    di, oai = make_document_intelligence_client(settings), make_openai_client(settings)
    pipeline = ExtractionPipeline(di, oai, max_retries=settings.max_retries,
                                  ocr_cache_dir=REPO_ROOT / ".cache" / "ocr_by_hash")
    records = []
    try:
        for model in models:
            for doc in docs:
                for i in range(runs):
                    result = await pipeline.run(doc.data, deployment_of[model], source=f"eval:{doc.name}")
                    pred = leaf_paths(result.form.model_dump())
                    fields = {}
                    for path, truth in doc.truth.items():
                        exact, lenient, outcome = compare(path, truth, pred[path])
                        fields[path] = {"truth": truth, "pred": pred[path], "exact": exact, "lenient": lenient,
                                        "outcome": outcome}
                    records.append({
                        "model": model, "doc": doc.name, "kind": doc.kind, "run": i,
                        "model_version": result.extraction.model_version,
                        "prompt_version": result.extraction.prompt_version,
                        "llm_ms": result.extraction.latency_ms, "ocr_ms": result.timings_ms["ocr"],
                        "ocr_cached": result.ocr_cached,
                        "prompt_tokens": result.extraction.usage.prompt_tokens,
                        "completion_tokens": result.extraction.usage.completion_tokens,
                        "validation_status": result.validation.status,
                        "checkbox_disagreements": [n.field for n in result.notes if n.kind == "checkbox_disagreement"],
                        "checkbox_fallbacks": [n.field for n in result.notes if n.kind == "checkbox_fallback"],
                        "flagged_fields": sorted({i.field for i in result.validation.issues
                                                  if i.level in ("error", "warning")}),
                        "fields": fields,
                    })
                    print(f"{model:<12} {doc.name:<22} run {i + 1}/{runs}  "
                          f"lenient {_pct(sum(f['lenient'] for f in fields.values()), len(fields))}%", flush=True)
    finally:
        await di.close()
        await oai.close()

    summary = summarize(records, models, docs)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    meta = {"timestamp": stamp, "draft_ground_truth": draft, "runs_per_doc": runs, "models": models,
            "documents": [d.name for d in docs], "prices_usd_per_1m": PRICES}
    full = RESULTS_DIR / f"{stamp}.json"
    full.write_text(json.dumps({"meta": meta, "summary": summary, "records": records}, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    (RESULTS_DIR / "latest.md").write_text(render_markdown(meta, summary), encoding="utf-8")
    return full


def summarize(records: list[dict], models: list[str], docs: list[EvalDoc]) -> dict:
    out: dict = {}
    field_names = list(docs[0].truth)
    for model in models:
        recs = [r for r in records if r["model"] == model]
        originals = [r for r in recs if r["kind"] == "original"]
        cells = [f for r in originals for f in r["fields"].values()]
        outcomes = defaultdict(int)
        for c in cells:
            outcomes[c["outcome"]] += 1
        per_field = {
            path: _pct(sum(r["fields"][path]["lenient"] for r in originals), len(originals)) for path in field_names
        }
        per_doc = {
            d.name: _pct(sum(f["lenient"] for r in recs if r["doc"] == d.name for f in r["fields"].values()),
                         sum(len(r["fields"]) for r in recs if r["doc"] == d.name))
            for d in docs
        }
        # Run-to-run consistency: share of (doc, field) whose prediction is identical across runs.
        by_doc_field = defaultdict(set)
        for r in originals:
            for path, f in r["fields"].items():
                by_doc_field[(r["doc"], path)].add(f["pred"])
        # How many extraction errors did the validation layer flag (same field, or its date block)?
        wrong = [(r, p) for r in recs for p, f in r["fields"].items() if not f["lenient"]]
        caught = sum(any(p == f or p.startswith(f + ".") for f in r["flagged_fields"]) for r, p in wrong)
        llm_ms = [r["llm_ms"] for r in recs]
        ocr_ms = [r["ocr_ms"] for r in recs if not r["ocr_cached"]]
        price_in, price_out = PRICES[model]
        costs = [(r["prompt_tokens"] * price_in + r["completion_tokens"] * price_out) / 1e6 for r in recs]
        out[model] = {
            "exact_accuracy": _pct(sum(c["exact"] for c in cells), len(cells)),
            "lenient_accuracy": _pct(sum(c["lenient"] for c in cells), len(cells)),
            "outcomes": dict(outcomes),
            "per_field_lenient": per_field,
            "per_doc_lenient": per_doc,
            "run_consistency": _pct(sum(len(v) == 1 for v in by_doc_field.values()), len(by_doc_field)),
            "llm_ms_p50": round(statistics.median(llm_ms)),
            "llm_ms_p95": round(sorted(llm_ms)[max(0, int(len(llm_ms) * 0.95) - 1)]),
            "ocr_ms_p50_uncached": round(statistics.median(ocr_ms)) if ocr_ms else "n/a (cached)",
            "avg_prompt_tokens": round(statistics.mean(r["prompt_tokens"] for r in recs)),
            "avg_completion_tokens": round(statistics.mean(r["completion_tokens"] for r in recs)),
            "cost_per_doc_usd": round(statistics.mean(costs), 5),
            "checkbox_disagreements": sum(len(r["checkbox_disagreements"]) for r in recs),
            "checkbox_fallbacks": sum(len(r["checkbox_fallbacks"]) for r in recs),
            "extraction_errors_flagged_by_validation": f"{caught}/{len(wrong)}",
            "errors": [
                {"doc": r["doc"], "run": r["run"], "field": p, **{k: f[k] for k in ("truth", "pred", "outcome")}}
                for r in recs for p, f in r["fields"].items() if not f["lenient"]
            ],
        }
    return out


def render_markdown(meta: dict, summary: dict) -> str:
    models = meta["models"]
    lines = [f"# Part 1 evaluation ({meta['timestamp']})", ""]
    if meta["draft_ground_truth"]:
        lines += [f"> **DRAFT** ground truth (not reviewed yet) for: {', '.join(meta['draft_ground_truth'])}. "
                  "Numbers for those documents are provisional.", ""]
    lines += [
        f"{len(meta['documents'])} documents ({', '.join(meta['documents'])}) × {meta['runs_per_doc']} runs per model. "
        "Headline accuracy is computed on the 3 Hebrew sample forms; the English-filled form and the robustness "
        "variants are reported per document. "
        "Lenient = exact, or a fuzzy ratio ≥ 90 for the four long free-text fields.",
        "",
        "## Model comparison",
        "",
        "| Metric | " + " | ".join(models) + " |",
        "|---|" + "---|" * len(models),
    ]
    rows = [
        ("Exact accuracy (%)", "exact_accuracy"), ("Lenient accuracy (%)", "lenient_accuracy"),
        ("Run-to-run consistency (%)", "run_consistency"), ("LLM latency p50 (ms)", "llm_ms_p50"),
        ("LLM latency p95 (ms)", "llm_ms_p95"), ("OCR latency p50, uncached (ms)", "ocr_ms_p50_uncached"),
        ("Avg prompt / completion tokens", None), ("Est. cost per document (USD)", "cost_per_doc_usd"),
        ("Checkbox pairing vs model disagreements", "checkbox_disagreements"),
        ("Checkbox groups left to the model (fallback)", "checkbox_fallbacks"),
        ("Extraction errors flagged by validation (no ground truth needed)", "extraction_errors_flagged_by_validation"),
    ]
    for label, key in rows:
        if key is None:
            vals = [f"{summary[m]['avg_prompt_tokens']} / {summary[m]['avg_completion_tokens']}" for m in models]
        else:
            vals = [str(summary[m][key]) for m in models]
        lines.append(f"| {label} | " + " | ".join(vals) + " |")
    lines.append("| Errors (missed / hallucinated / wrong) | " + " | ".join(
        f"{summary[m]['outcomes'].get('missed', 0)} / {summary[m]['outcomes'].get('hallucinated', 0)} / "
        f"{summary[m]['outcomes'].get('wrong', 0)}" for m in models) + " |")
    lines += ["", "## Accuracy per document (lenient %)", "", "| Document | " + " | ".join(models) + " |",
              "|---|" + "---|" * len(models)]
    for doc in summary[models[0]]["per_doc_lenient"]:
        lines.append(f"| {doc} | " + " | ".join(str(summary[m]["per_doc_lenient"][doc]) for m in models) + " |")
    lines += ["", "## Accuracy per field (lenient %, original forms)", "", "| Field | " + " | ".join(models) + " |",
              "|---|" + "---|" * len(models)]
    for path in summary[models[0]]["per_field_lenient"]:
        vals = [summary[m]["per_field_lenient"][path] for m in models]
        mark = "" if min(vals) == 100.0 else " ⚠"
        lines.append(f"| `{path}`{mark} | " + " | ".join(str(v) for v in vals) + " |")
    lines += ["", "## Every miss", ""]
    for m in models:
        errs = summary[m]["errors"]
        lines.append(f"**{m}**: {len(errs)} field errors")
        lines += [f"- {e['doc']} run {e['run'] + 1} `{e['field']}` ({e['outcome']}): expected `{e['truth']}`, "
                  f"got `{e['pred']}`" for e in errs]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", nargs="+", choices=list(PRICES), default=list(PRICES))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--no-variants", action="store_true", help="skip the JPG/rotated robustness variants")
    parser.add_argument("--allow-draft", action="store_true", help="run against unreviewed ground truth")
    args = parser.parse_args()
    path = asyncio.run(run(args.models, args.runs, not args.no_variants, args.allow_draft))
    print(f"\nResults: {path}\nSummary: {RESULTS_DIR / 'latest.md'}")
