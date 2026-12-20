"""End-to-end Part 1 pipeline: file bytes -> OCR -> LLM extraction -> post-processing.

Clients are injected; nothing here reads environment variables. An optional on-disk OCR
cache (keyed by file hash) makes the eval harness and repeated UI runs cheap.
"""

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from azure.ai.documentintelligence.aio import DocumentIntelligenceClient
from openai import AsyncAzureOpenAI

from part1.extractor import ExtractionResult, extract_fields
from part1.layout import checkbox_labels
from part1.ocr import OcrResult, run_ocr
from part1.postprocess import Note, postprocess
from part1.schema import Form283
from part1.validation import ValidationReport, validate
from shared.logging import log_event, request_id_var
from shared.pricing import estimate_cost_usd
from shared.text import atomic_write_bytes

logger = logging.getLogger(__name__)

_MAGIC = {b"%PDF": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG": "png"}
MAX_FILE_BYTES = 20 * 1024 * 1024


class UnsupportedFileError(ValueError):
    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason  # "file_type" | "file_size"


def detect_file_type(data: bytes) -> str:
    for magic, kind in _MAGIC.items():
        if data.startswith(magic):
            return kind
    raise UnsupportedFileError("Unsupported file type. Upload a PDF, JPG or PNG.", "file_type")


@dataclass
class PipelineResult:
    form: Form283
    notes: list[Note]
    uncertain_fields: list[str]
    ocr: OcrResult
    extraction: ExtractionResult
    validation: ValidationReport
    timings_ms: dict[str, int] = field(default_factory=dict)
    ocr_cached: bool = False

    @property
    def cost_usd(self) -> float | None:
        u = self.extraction.usage
        return estimate_cost_usd(self.extraction.model_version, u.prompt_tokens, u.completion_tokens)

    def summary_line(self, source: str) -> str:
        """One-line run summary for the CLI and logs (OCR/LLM latency, tokens, cost, validation)."""
        t, u = self.timings_ms, self.extraction.usage
        cached = " (cached)" if self.ocr_cached else ""
        cost = f"~${self.cost_usd:.4f}" if self.cost_usd is not None else "cost n/a"
        return (f"{source}: OCR {t['ocr']} ms{cached} | LLM {t['llm']} ms | total {t['total']} ms | "
                f"tokens {u.prompt_tokens}/{u.completion_tokens} | {cost} | {self.extraction.model_version} | "
                f"validation: {self.validation.status} ({len(self.validation.errors)} errors, "
                f"{len(self.validation.warnings)} warnings)")

    def form_json(self) -> str:
        return json.dumps(self.form.model_dump(), ensure_ascii=False, indent=2)


class ExtractionPipeline:
    def __init__(
        self,
        di_client: DocumentIntelligenceClient,
        openai_client: AsyncAzureOpenAI,
        *,
        max_retries: int,
        ocr_cache_dir: Path | None = None,
    ) -> None:
        self._di = di_client
        self._openai = openai_client
        self._max_retries = max_retries
        self._cache_dir = ocr_cache_dir

    async def _ocr(self, data: bytes) -> tuple[OcrResult, bool]:
        cache_file = None
        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"{hashlib.sha256(data).hexdigest()[:24]}.json"
            if cache_file.exists():
                return OcrResult.from_dict(json.loads(cache_file.read_text(encoding="utf-8"))), True
        # Form 283 data is on page 1; page 2 is printed instructions.
        ocr = await run_ocr(self._di, data, max_retries=self._max_retries, pages="1")
        if cache_file is not None:
            atomic_write_bytes(cache_file, json.dumps(ocr.to_dict(), ensure_ascii=False).encode("utf-8"))
        return ocr, False

    async def run(self, data: bytes, deployment: str, *, source: str = "upload") -> PipelineResult:
        token = request_id_var.set(uuid.uuid4().hex[:12])
        try:
            if len(data) > MAX_FILE_BYTES:
                raise UnsupportedFileError("File is larger than 20 MB.", "file_size")
            file_type = detect_file_type(data)
            started = time.perf_counter()
            log_event(logger, "pipeline_start", source=source, file_type=file_type, size=len(data),
                      deployment=deployment)

            ocr, cached = await self._ocr(data)
            ocr_ms = round((time.perf_counter() - started) * 1000)
            extraction = await extract_fields(self._openai, deployment, ocr, max_retries=self._max_retries)
            form, notes = postprocess(extraction.response.form, checkbox_labels(ocr))
            report = validate(form, notes=notes, uncertain_fields=extraction.response.uncertain_fields, ocr=ocr)
            total_ms = round((time.perf_counter() - started) * 1000)

            log_event(logger, "pipeline_done", source=source, ocr_cached=cached, ocr_ms=ocr_ms,
                      llm_ms=extraction.latency_ms, total_ms=total_ms, postprocess_notes=len(notes),
                      model=extraction.model_version, prompt_tokens=extraction.usage.prompt_tokens,
                      completion_tokens=extraction.usage.completion_tokens,
                      cost_usd=estimate_cost_usd(extraction.model_version, extraction.usage.prompt_tokens,
                                                 extraction.usage.completion_tokens),
                      validation_status=report.status, errors=len(report.errors), warnings=len(report.warnings),
                      completeness=report.completeness["overall"])
            return PipelineResult(
                form=form,
                notes=notes,
                uncertain_fields=extraction.response.uncertain_fields,
                ocr=ocr,
                extraction=extraction,
                validation=report,
                timings_ms={"ocr": ocr_ms, "llm": extraction.latency_ms, "total": total_ms},
                ocr_cached=cached,
            )
        finally:
            request_id_var.reset(token)
