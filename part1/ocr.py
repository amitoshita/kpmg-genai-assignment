"""OCR with Azure Document Intelligence `prebuilt-layout`.

We use the markdown output (reading order, tables, ☒/☐ selection marks) as the
LLM's main input, and keep word-level confidences and selection-mark geometry for the
checkbox annotation and the validation report. The PDF's embedded text layer is never used:
its Hebrew is stored in visual (reversed) order.
"""

import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from azure.ai.documentintelligence.aio import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeResult, DocumentContentFormat

from shared.logging import log_event
from shared.retry import with_retry

logger = logging.getLogger(__name__)

Polygon = list[float]  # [x1, y1, x2, y2, ...] in page units (inches for PDF, pixels for images)


@dataclass(frozen=True)
class OcrWord:
    text: str
    confidence: float
    polygon: Polygon
    page: int


@dataclass(frozen=True)
class OcrSelectionMark:
    selected: bool
    confidence: float
    polygon: Polygon
    page: int


@dataclass(frozen=True)
class OcrLine:
    text: str
    polygon: Polygon
    page: int


@dataclass
class OcrResult:
    markdown: str
    words: list[OcrWord] = field(default_factory=list)
    lines: list[OcrLine] = field(default_factory=list)
    selection_marks: list[OcrSelectionMark] = field(default_factory=list)
    page_sizes: dict[int, tuple[float, float]] = field(default_factory=dict)  # page -> (width, height)
    page_angles: dict[int, float] = field(default_factory=dict)  # page -> skew in degrees (DI `angle`)
    latency_ms: int = 0

    @classmethod
    def from_analyze_result(cls, result: AnalyzeResult, latency_ms: int = 0) -> "OcrResult":
        words, lines, marks, sizes, angles = [], [], [], {}, {}
        for page in result.pages or []:
            sizes[page.page_number] = (page.width or 1.0, page.height or 1.0)
            angles[page.page_number] = page.angle or 0.0
            for w in page.words or []:
                words.append(OcrWord(w.content, w.confidence, list(w.polygon or []), page.page_number))
            for ln in page.lines or []:
                lines.append(OcrLine(ln.content, list(ln.polygon or []), page.page_number))
            for m in page.selection_marks or []:
                marks.append(OcrSelectionMark(
                    m.state == "selected", m.confidence, list(m.polygon or []), page.page_number,
                ))
        return cls(
            markdown=result.content or "",
            words=words,
            lines=lines,
            selection_marks=marks,
            page_sizes=sizes,
            page_angles=angles,
            latency_ms=latency_ms,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OcrResult":
        return cls(
            markdown=data["markdown"],
            words=[OcrWord(**w) for w in data["words"]],
            lines=[OcrLine(**ln) for ln in data["lines"]],
            selection_marks=[OcrSelectionMark(**m) for m in data["selection_marks"]],
            page_sizes={int(k): tuple(v) for k, v in data["page_sizes"].items()},
            page_angles={int(k): v for k, v in data.get("page_angles", {}).items()},
            latency_ms=data.get("latency_ms", 0),
        )

    @property
    def page_count(self) -> int:
        return len(self.page_sizes)

    @property
    def mean_word_confidence(self) -> float:
        return sum(w.confidence for w in self.words) / len(self.words) if self.words else 0.0


async def run_ocr(
    client: DocumentIntelligenceClient, data: bytes, *, max_retries: int, pages: str | None = None,
) -> OcrResult:
    """Analyze a PDF or image. `pages` like "1" limits analysis (form 283 data is on page 1)."""
    started = time.perf_counter()

    async def call() -> AnalyzeResult:
        poller = await client.begin_analyze_document(
            "prebuilt-layout",
            body=data,
            content_type="application/octet-stream",
            output_content_format=DocumentContentFormat.MARKDOWN,
            pages=pages,
        )
        return await poller.result()

    result = await with_retry(call, operation="document_intelligence.layout", max_retries=max_retries)
    latency_ms = round((time.perf_counter() - started) * 1000)
    ocr = OcrResult.from_analyze_result(result, latency_ms)
    log_event(
        logger, "ocr_done", latency_ms=latency_ms, pages=ocr.page_count, words=len(ocr.words),
        selection_marks=len(ocr.selection_marks),
        selected_marks=sum(m.selected for m in ocr.selection_marks),
        mean_confidence=round(ocr.mean_word_confidence, 3),
    )
    return ocr
