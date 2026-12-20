"""Gradio UI for Part 1: upload a form 283 (PDF/JPG/PNG) and get the extracted JSON.

    uv run python -m part1.app        # http://localhost:7860

Hebrew RTL by default with an English toggle (shared theme in `shared.ui`). The extracted JSON
and the validation report are shown side by side.
"""

import os

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")  # no telemetry from an app handling PII

import logging
import tempfile
from pathlib import Path
from typing import Any

import gradio as gr
import openai
from azure.core.exceptions import AzureError

from part1.extractor import ExtractionError
from part1.layout import checkbox_summary, layout_rows
from part1.messages import field_label, localize
from part1.pipeline import ExtractionPipeline, PipelineResult, UnsupportedFileError
from part1.schema import leaf_paths
from shared.azure_clients import Deployments, make_document_intelligence_client, make_openai_client
from shared.bidi import bdi, chip, iso_html, iso_text
from shared.config import REPO_ROOT, get_settings
from shared.logging import log_event, setup_logging
from shared.ui import CSS, HEAD, LANG_CHOICES, SET_DIRECTION_JS, THEME, badge, direction, esc, header_html

logger = logging.getLogger(__name__)
SAMPLES = sorted((REPO_ROOT / "phase1_data").glob("283_ex*.pdf"))

TEXT: dict[str, dict[str, Any]] = {
    "he": {
        "title": "חילוץ שדות מטופס 283 (ביטוח לאומי)",
        "subtitle": "OCR עם Azure Document Intelligence, חילוץ עם Azure OpenAI, ופלט JSON בסכמה הנדרשת. "
                    "הטופס יכול להיות ממולא בעברית או באנגלית.",
        "badges": ("Document Intelligence", "GPT-4o", "אימות אוטומטי"),
        "file": "טופס (PDF / JPG / PNG)", "model": "מודל חילוץ", "run": "חילוץ שדות", "samples": "טפסים לדוגמה",
        "json": "ה-JSON שחולץ", "download": "הורדת JSON", "report": "דוח אימות",
        "fields_tab": "שדות", "json_tab": "JSON", "col_field": "שדה", "col_value": "ערך",
        "fields_empty": "השדות שחולצו יופיעו כאן לאחר החילוץ.",
        "ocr": "פרטי OCR (מה שהמודל ראה)", "layout": "שורות פריסה + התאמת תיבות סימון", "markdown": "Markdown של DI",
        "empty_report": "העלו טופס ולחצו על \"חילוץ שדות\" כדי לראות את דוח האימות.",
        "status": {"ok": "תקין", "needs review": "דורש בדיקה", "errors": "שגיאות", "not form 283": "לא טופס 283"},
        "not_283_title": "המסמך אינו נראה כמו טופס 283 (בל/283)",
        "not_283_body": "המערכת מותאמת לטופס 283 של המוסד לביטוח לאומי. השדות שלהלן עלולים להיות ריקים או שגויים. "
                        "יש להעלות טופס 283.",
        "schema_ok": "מבנה JSON תקין", "schema_bad": "מבנה JSON לא תקין",
        "counts": "{e} שגיאות · {w} אזהרות · {i} תיקונים אוטומטיים",
        "completeness": "שלמות", "metrics": {
            "overall": "כל השדות", "key_fields": "שדות מפתח", "claimant_sections": "סעיפי התובע (1–4) ותאריכים",
            "medical_institution_section": "סעיף המוסד הרפואי (לרוב ריק)"},
        "confidence": "ביטחון OCR בערכים שחולצו: מינימום {min} · ממוצע {mean}",
        "findings": "ממצאים", "no_findings": "אין ממצאים.",
        "levels": {"error": "שגיאה", "warning": "אזהרה", "info": "תיקון"},
        "empty_fields": "שדות ריקים",
        "need_file": "יש להעלות קובץ PDF, JPG או PNG.",
        "file_type": "סוג הקובץ אינו נתמך. יש להעלות PDF, JPG או PNG.",
        "file_size": "הקובץ גדול מ-20MB.",
        "azure_down": "שירות Azure אינו זמין כרגע. נסו שוב בעוד דקה.",
        "model_failed": "המודל לא הצליח לחלץ את המסמך: {e}",
    },
    "en": {
        "title": "Form 283 field extraction (National Insurance)",
        "subtitle": "OCR with Azure Document Intelligence, extraction with Azure OpenAI, and JSON in the required "
                    "schema. The form may be filled in Hebrew or English.",
        "badges": ("Document Intelligence", "GPT-4o", "Automatic validation"),
        "file": "Form (PDF / JPG / PNG)", "model": "Extraction model", "run": "Extract fields",
        "samples": "Sample forms", "json": "Extracted JSON", "download": "Download JSON", "report": "Validation report",
        "fields_tab": "Fields", "json_tab": "JSON", "col_field": "Field", "col_value": "Value",
        "fields_empty": "Extracted fields appear here after extraction.",
        "ocr": "OCR details (what the model saw)", "layout": "Layout rows + checkbox pairing",
        "markdown": "Document Intelligence markdown",
        "empty_report": "Upload a form and press \"Extract fields\" to see the validation report.",
        "status": {"ok": "OK", "needs review": "Needs review", "errors": "Errors", "not form 283": "Not form 283"},
        "not_283_title": "This does not look like form 283 (בל/283)",
        "not_283_body": "The system targets National Insurance form 283. The fields below may be empty or wrong. "
                        "Please upload a form 283.",
        "schema_ok": "Valid JSON structure", "schema_bad": "Invalid JSON structure",
        "counts": "{e} errors · {w} warnings · {i} automatic corrections",
        "completeness": "Completeness", "metrics": {
            "overall": "All fields", "key_fields": "Key fields", "claimant_sections": "Claimant sections 1–4 + dates",
            "medical_institution_section": "Medical-institution section (often blank)"},
        "confidence": "OCR confidence of extracted values: min {min} · mean {mean}",
        "findings": "Findings", "no_findings": "No findings.",
        "levels": {"error": "error", "warning": "warning", "info": "corrected"},
        "empty_fields": "Empty fields",
        "need_file": "Upload a PDF, JPG or PNG first.",
        "file_type": "Unsupported file type. Upload a PDF, JPG or PNG.",
        "file_size": "The file is larger than 20 MB.",
        "azure_down": "An Azure service is unavailable right now. Please try again in a minute.",
        "model_failed": "The model could not extract this document: {e}",
    },
}
STATUS_PILL = {"ok": "pill-ok", "needs review": "pill-warning", "errors": "pill-error", "not form 283": "pill-error"}
LEVEL_PILL = {"error": "pill-error", "warning": "pill-warning", "info": "pill-info"}

_pipeline: ExtractionPipeline | None = None


def get_pipeline() -> ExtractionPipeline:
    """Build clients on first use, inside Gradio's event loop, and reuse them across requests."""
    global _pipeline
    if _pipeline is None:
        settings = get_settings()
        _pipeline = ExtractionPipeline(
            make_document_intelligence_client(settings),
            make_openai_client(settings),
            max_retries=settings.max_retries,
            ocr_cache_dir=REPO_ROOT / ".cache" / "ocr_by_hash",
        )
    return _pipeline


def _deployment(choice: str) -> str:
    deployments = Deployments.from_settings(get_settings())
    return deployments.gpt4o if choice == "gpt-4o" else deployments.gpt4o_mini


# --- rendering ------------------------------------------------------------------------


def render_report(report: dict[str, Any] | None, metrics: dict[str, Any] | None, lang: str) -> str:
    """Validation report card. All text goes through the bidi helpers: Latin fragments and values are isolated."""
    t = TEXT[lang]
    if report is None:
        return (f'<div class="card" dir="{direction(lang)}"><h3>{iso_html(t["report"])}</h3>'
                f'<p class="muted">{iso_html(t["empty_report"])}</p></div>')
    issues = report["issues"]
    n = {lvl: sum(i["level"] == lvl for i in issues) for lvl in ("error", "warning", "info")}
    status = report["status"]
    form_type = report.get("form_type")
    banner = ""
    if form_type and not form_type["is_form_283"]:
        banner = (f'<div class="alert-banner" role="alert"><strong>⚠️ {iso_html(t["not_283_title"])}</strong>'
                  f'<div>{iso_html(t["not_283_body"])}</div></div>')
    head = (f'<div class="badges"><span class="pill {STATUS_PILL[status]}">{iso_html(t["status"][status])}</span>'
            + badge(t["schema_ok"] if report["schema_valid"] else t["schema_bad"],
                    "badge-clalit" if report["schema_valid"] else "badge-meuhedet")
            + "</div>"
            + '<p class="muted" style="margin:8px 0 14px">'
            + iso_html(t["counts"].format(e=n["error"], w=n["warning"], i=n["info"])) + "</p>")
    bars = "".join(
        f'<div class="metric-row"><span>{iso_html(t["metrics"][key])}</span><span>{bdi(f"{value:.0f}%")}</span></div>'
        f'<div class="progress"><span style="width:{max(0.0, min(100.0, value)):.0f}%"></span></div>'
        for key, value in report["completeness"].items()
    )
    conf = [v for v in report["field_confidence"].values() if v is not None]
    conf_line = ""
    if conf:
        conf_text = t["confidence"].format(min=f"{min(conf):.2f}", mean=f"{sum(conf) / len(conf):.2f}")
        conf_line = f'<p class="muted">{iso_html(conf_text)}</p>'
    rows = "".join(
        f'<li><span class="pill {LEVEL_PILL[i["level"]]}">{iso_html(t["levels"][i["level"]])}</span>'
        f'<div><div>{chip(i["field"])}</div><div class="msg">{localize(i, lang)}</div></div></li>'
        for i in issues
    ) or f'<li class="muted">{iso_html(t["no_findings"])}</li>'
    empty = ""
    if report["empty_fields"]:
        empty = (f'<p class="muted" style="margin:12px 0 4px">{iso_html(t["empty_fields"])}</p>'
                 f'<div class="chips">{"".join(chip(f) for f in report["empty_fields"])}</div>')
    meta = ""
    if metrics:
        cached = " (cache)" if metrics["ocr_cached"] else ""
        cost = f' · ~${metrics["cost_usd"]:.4f}' if metrics.get("cost_usd") is not None else ""
        meta = (f'<details class="debug" dir="ltr"><summary>{esc(metrics["model_version"])} · {metrics["total_ms"]} ms'
                f'</summary><div class="muted">OCR {metrics["ocr_ms"]} ms{cached} · LLM {metrics["llm_ms"]} ms · '
                f'tokens {metrics["prompt_tokens"]}/{metrics["completion_tokens"]}{cost} · '
                f'prompt <code>{esc(metrics["prompt_version"])}</code></div></details>')
    return (f'<div class="card" dir="{direction(lang)}"><h3>{iso_html(t["report"])}</h3>{banner}{head}'
            f'<h3 style="font-size:0.95rem">{iso_html(t["completeness"])}</h3>{bars}{conf_line}'
            f'<h3 style="font-size:0.95rem;margin-top:14px">{iso_html(t["findings"])}</h3>'
            f'<ul class="findings">{rows}</ul>{empty}{meta}</div>')


DATE_BLOCKS = ("dateOfBirth", "dateOfInjury", "formFillingDate", "formReceiptDateAtClinic")


def render_fields(form: dict[str, Any] | None, lang: str) -> str:
    """Readable view of the extracted fields: label + value table in the UI language (RTL in Hebrew)."""
    t = TEXT[lang]
    if form is None:
        return f'<div class="card" dir="{direction(lang)}"><p class="muted">{iso_html(t["fields_empty"])}</p></div>'
    flat = leaf_paths(form)
    rows, done = [], set()
    for path, value in flat.items():
        block = path.split(".")[0]
        if block in DATE_BLOCKS:
            if block in done:
                continue
            done.add(block)
            d = form[block]
            value = "/".join(p for p in (d["day"], d["month"], d["year"])) if any(d.values()) else ""
            path = block
        shown = bdi(value) if value else '<span class="empty">—</span>'
        rows.append(f'<tr><th scope="row">{iso_html(field_label(path, lang))}</th><td>{shown}</td></tr>')
    return (f'<div class="card" dir="{direction(lang)}"><table class="fields-table">'
            f'<thead><tr><th>{iso_html(t["col_field"])}</th><th>{iso_html(t["col_value"])}</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def render_header(lang: str) -> str:
    t = TEXT[lang]
    badges = "".join(badge(b, c) for b, c in zip(t["badges"], ("badge-maccabi", "badge-neutral", "badge-clalit"),
                                                 strict=True))
    return header_html(t["title"], t["subtitle"], badges, lang)


def _metrics(result: PipelineResult) -> dict[str, Any]:
    t, u = result.timings_ms, result.extraction.usage
    return {"model_version": result.extraction.model_version, "prompt_version": result.extraction.prompt_version,
            "ocr_ms": t["ocr"], "llm_ms": t["llm"], "total_ms": t["total"], "ocr_cached": result.ocr_cached,
            "prompt_tokens": u.prompt_tokens, "completion_tokens": u.completion_tokens, "cost_usd": result.cost_usd}


# --- events ---------------------------------------------------------------------------


async def extract(file_path: str | None, model_choice: str, lang: str):
    t = TEXT[lang]
    if not file_path:
        raise gr.Error(t["need_file"])
    path = Path(file_path)
    try:
        result = await get_pipeline().run(path.read_bytes(), _deployment(model_choice), source=path.name)
    except UnsupportedFileError as exc:
        raise gr.Error(t.get(exc.reason, str(exc))) from exc
    except ExtractionError as exc:
        raise gr.Error(t["model_failed"].format(e=exc)) from exc
    except (openai.APIError, AzureError) as exc:
        log_event(logger, "ui_azure_error", level=logging.ERROR, error_type=type(exc).__name__)
        raise gr.Error(t["azure_down"]) from exc

    form_json = result.form_json()
    out_file = Path(tempfile.mkdtemp()) / f"{path.stem}.json"
    out_file.write_text(form_json, encoding="utf-8")
    debug = f"{layout_rows(result.ocr)}\n\nCHECKBOXES\n{checkbox_summary(result.ocr)}"
    last = {"report": result.validation.to_dict(), "metrics": _metrics(result), "form": result.form.model_dump()}
    return (form_json, str(out_file), render_report(last["report"], last["metrics"], lang), last, debug,
            result.ocr.markdown, render_fields(last["form"], lang))


def set_language(choice: str, last: dict[str, Any] | None):
    lang = "he" if choice == LANG_CHOICES[0] else "en"
    t = TEXT[lang]
    report = render_report(last["report"] if last else None, last["metrics"] if last else None, lang)
    fields = render_fields(last["form"] if last else None, lang)
    lbl = lambda key: gr.update(label=iso_text(t[key]))  # noqa: E731 - Gradio labels are plain text: FSI/PDI isolates
    return (choice, lang, render_header(lang), report, lbl("file"), lbl("model"), gr.update(value=t["run"]),
            lbl("json"), lbl("download"), lbl("ocr"), lbl("layout"), lbl("markdown"), lbl("samples"),
            fields, lbl("fields_tab"), lbl("json_tab"))


def build_app() -> gr.Blocks:
    t = TEXT["he"]

    def label(key: str) -> str:
        return iso_text(t[key])  # Gradio labels are plain text: isolate Latin fragments with FSI/PDI

    with gr.Blocks(title="Form 283 Extractor") as demo:
        lang_state = gr.State("he")
        last_result = gr.State(None)
        with gr.Row(elem_id="lang-row"):
            lang = gr.Radio(LANG_CHOICES, value=LANG_CHOICES[0], show_label=False, container=False, scale=0,
                            min_width=190, elem_id="lang-toggle")
        header = gr.HTML(render_header("he"))
        with gr.Row(equal_height=False):
            file_in = gr.File(label=label("file"), file_types=[".pdf", ".jpg", ".jpeg", ".png"], type="filepath",
                              scale=2, min_width=260, height=150, elem_id="file-in")
            with gr.Column(scale=1, min_width=240):
                model_in = gr.Radio(["gpt-4o", "gpt-4o-mini"], value="gpt-4o", label=label("model"))
                run_btn = gr.Button(t["run"], variant="primary", size="lg")
        examples = gr.Examples([[str(p)] for p in SAMPLES], inputs=[file_in], label=label("samples"))
        with gr.Row(equal_height=False):
            with gr.Column(scale=1, min_width=340):
                with gr.Tabs():
                    with gr.Tab(label("fields_tab")) as fields_tab:
                        fields_out = gr.HTML(render_fields(None, "he"))
                    with gr.Tab(label("json_tab")) as json_tab:
                        json_out = gr.Code(label=label("json"), language="json", elem_id="json-out", lines=28)
                        download_out = gr.File(label=label("download"), height=80)
            with gr.Column(scale=1, min_width=340):
                report_out = gr.HTML(render_report(None, None, "he"))
        with gr.Accordion(label("ocr"), open=False, elem_id="ocr-acc") as ocr_acc:
            layout_out = gr.Textbox(label=label("layout"), lines=18, rtl=True)
            markdown_out = gr.Textbox(label=label("markdown"), lines=18, rtl=True)

        run_btn.click(
            extract, inputs=[file_in, model_in, lang_state],
            outputs=[json_out, download_out, report_out, last_result, layout_out, markdown_out, fields_out],
        )
        lang.change(
            set_language, inputs=[lang, last_result],
            outputs=[lang, lang_state, header, report_out, file_in, model_in, run_btn, json_out, download_out,
                     ocr_acc, layout_out, markdown_out, examples.dataset, fields_out, fields_tab, json_tab],
            js=SET_DIRECTION_JS,
        )
    return demo


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_dir, filename="part1.jsonl")
    missing = settings.missing_azure_settings()
    if missing:
        raise SystemExit(f"Missing settings in .env: {', '.join(missing)}")
    log_event(logger, "part1_app_start")
    port = int(os.getenv("PART1_PORT", "7860"))
    build_app().queue(default_concurrency_limit=4).launch(
        server_name=os.getenv("SERVER_HOST", "127.0.0.1"), server_port=port, theme=THEME, css=CSS, head=HEAD,
    )


if __name__ == "__main__":
    main()
