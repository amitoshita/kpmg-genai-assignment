"""Gradio UI for Part 1: upload a form 283 (PDF/JPG/PNG) and get the extracted JSON.

    uv run python -m part1.app        # http://localhost:7860
"""

import os

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")  # no telemetry from an app handling PII

import logging
import tempfile
from pathlib import Path

import gradio as gr
import openai
from azure.core.exceptions import AzureError

from part1.extractor import ExtractionError
from part1.layout import checkbox_summary, layout_rows
from part1.pipeline import ExtractionPipeline, PipelineResult, UnsupportedFileError
from shared.azure_clients import Deployments, make_document_intelligence_client, make_openai_client
from shared.config import REPO_ROOT, get_settings
from shared.logging import log_event, setup_logging

logger = logging.getLogger(__name__)
SAMPLES = sorted((REPO_ROOT / "phase1_data").glob("283_ex*.pdf"))

CSS = """
#json-out .cm-content { unicode-bidi: plaintext; }
"""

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


_STATUS_BADGE = {"ok": "🟢 OK", "needs review": "🟡 Needs review", "errors": "🔴 Errors"}
_LEVEL_ICON = {"error": "🔴 error", "warning": "🟡 warning", "info": "🔵 info"}


def _validation_summary(result: PipelineResult) -> str:
    report = result.validation
    c = report.completeness
    conf = [v for v in report.field_confidence.values() if v is not None]
    lines = [
        f"### {_STATUS_BADGE[report.status]}",
        f"**Schema** {'valid ✓' if report.schema_valid else 'INVALID ✗'} · "
        f"**{len(report.errors)}** errors · **{len(report.warnings)}** warnings",
        "",
        "| Completeness | % |",
        "|---|---|",
        f"| Overall | {c['overall']} |",
        f"| Key fields (personal details, injury date/time, description) | {c['key_fields']} |",
        f"| Claimant sections 1-4 + header dates | {c['claimant_sections']} |",
        f"| Medical-institution section (often blank) | {c['medical_institution_section']} |",
        "",
        f"**OCR confidence of extracted values**: min {min(conf):.2f} · mean {sum(conf) / len(conf):.2f}"
        if conf else "",
    ]
    if report.empty_fields:
        lines.append(f"\n**Empty fields**: {', '.join(f'`{f}`' for f in report.empty_fields)}")
    return "\n".join(lines)


def _issue_rows(result: PipelineResult) -> list[list[str]]:
    return [[_LEVEL_ICON[i.level], i.field, i.message] for i in result.validation.issues]


def _metrics_markdown(result: PipelineResult) -> str:
    t, u = result.timings_ms, result.extraction.usage
    cached = " (cached)" if result.ocr_cached else ""
    return (
        f"**Model** `{result.extraction.model_version}` · **prompt** `{result.extraction.prompt_version}`  \n"
        f"**Latency** OCR {t['ocr']} ms{cached} · LLM {t['llm']} ms · total {t['total']} ms  \n"
        f"**Tokens** {u.prompt_tokens} in / {u.completion_tokens} out · "
        f"**OCR mean confidence** {result.ocr.mean_word_confidence:.3f}"
    )


async def extract(file_path: str | None, model_choice: str):
    if not file_path:
        raise gr.Error("Upload a PDF, JPG or PNG first.")
    path = Path(file_path)
    try:
        result = await get_pipeline().run(path.read_bytes(), _deployment(model_choice), source=path.name)
    except UnsupportedFileError as exc:
        raise gr.Error(str(exc)) from exc
    except ExtractionError as exc:
        raise gr.Error(f"The model could not extract this document: {exc}") from exc
    except (openai.APIError, AzureError) as exc:
        log_event(logger, "ui_azure_error", level=logging.ERROR, error_type=type(exc).__name__)
        raise gr.Error("An Azure service is unavailable right now. Please try again in a minute.") from exc

    form_json = result.form_json()
    out_file = Path(tempfile.mkdtemp()) / f"{path.stem}.json"
    out_file.write_text(form_json, encoding="utf-8")
    debug = f"{layout_rows(result.ocr)}\n\nCHECKBOXES\n{checkbox_summary(result.ocr)}"
    return (
        form_json, str(out_file), _validation_summary(result), _issue_rows(result), _metrics_markdown(result),
        debug, result.ocr.markdown,
    )


def build_app() -> gr.Blocks:
    with gr.Blocks(title="Form 283 Extractor") as demo:
        gr.Markdown(
            "# Form 283 field extraction\n"
            "Azure Document Intelligence (layout OCR) → Azure OpenAI structured output → JSON in the "
            "assignment schema. Forms filled in Hebrew or English. Empty string means the field "
            "isn't on the form or couldn't be read."
        )
        with gr.Row():
            with gr.Column(scale=1):
                file_in = gr.File(label="Form (PDF / JPG / PNG)", file_types=[".pdf", ".jpg", ".jpeg", ".png"],
                                  type="filepath")
                model_in = gr.Radio(["gpt-4o", "gpt-4o-mini"], value="gpt-4o", label="Extraction model")
                run_btn = gr.Button("Extract", variant="primary")
                gr.Examples([[str(p)] for p in SAMPLES], inputs=[file_in], label="Sample forms")
                metrics_out = gr.Markdown()
            with gr.Column(scale=2):
                json_out = gr.Code(label="Extracted JSON", language="json", elem_id="json-out", lines=30)
                download_out = gr.File(label="Download JSON")
            with gr.Column(scale=2):
                gr.Markdown("## Validation report")
                summary_out = gr.Markdown()
                issues_out = gr.Dataframe(
                    headers=["Level", "Field", "Finding"], datatype=["str", "str", "str"], wrap=True,
                    column_widths=["14%", "26%", "60%"], label="Findings (errors, then warnings, then corrections)",
                )
        with gr.Row():
            with gr.Column():
                with gr.Accordion("OCR details (what the model saw)", open=False):
                    layout_out = gr.Textbox(label="Layout rows + checkbox pairing", lines=20,
                                            rtl=True)
                    markdown_out = gr.Textbox(label="Document Intelligence markdown", lines=20,
                                              rtl=True)
        run_btn.click(
            extract, inputs=[file_in, model_in],
            outputs=[json_out, download_out, summary_out, issues_out, metrics_out, layout_out, markdown_out],
        )
    return demo


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_dir, filename="part1.jsonl")
    missing = settings.missing_azure_settings()
    if missing:
        raise SystemExit(f"Missing settings in .env: {', '.join(missing)}")
    log_event(logger, "part1_app_start")
    build_app().queue(default_concurrency_limit=4).launch(server_name="127.0.0.1", server_port=7860, css=CSS)


if __name__ == "__main__":
    main()
