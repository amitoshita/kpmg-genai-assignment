"""LLM extraction: OCR views -> `ExtractionResponse` via Azure OpenAI strict structured outputs.

`chat.completions.parse` sends the Pydantic model as a strict json_schema, so the response
always has exactly the README keys; we still re-validate through Pydantic on the way out.
"""

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from openai import AsyncAzureOpenAI

from part1.layout import checkbox_summary, layout_rows
from part1.ocr import OcrResult
from part1.schema import ExtractionResponse
from shared.logging import log_event
from shared.metrics import LLM_CALLS, LLM_LATENCY, LLM_TOKENS
from shared.prompts import Prompt, load_prompt
from shared.retry import with_retry

logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).parent / "prompts"


class ExtractionError(RuntimeError):
    """The model refused or returned no parseable output."""


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class ExtractionResult:
    response: ExtractionResponse
    deployment: str
    model_version: str
    prompt_version: str
    latency_ms: int
    usage: TokenUsage


def build_messages(ocr: OcrResult, system: Prompt, user: Prompt) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": system.render()},
        {
            "role": "user",
            "content": user.render(
                layout_rows=layout_rows(ocr) or "(none)",
                checkboxes=checkbox_summary(ocr) or "(no checkboxes detected)",
                markdown=ocr.markdown,
            ),
        },
    ]


async def extract_fields(
    client: AsyncAzureOpenAI, deployment: str, ocr: OcrResult, *, max_retries: int,
) -> ExtractionResult:
    system = load_prompt(PROMPT_DIR, "extract_283_system")
    user = load_prompt(PROMPT_DIR, "extract_283_user")
    messages = build_messages(ocr, system, user)
    started = time.perf_counter()

    async def call():
        return await client.chat.completions.parse(
            model=deployment, messages=messages, response_format=ExtractionResponse,
            temperature=0, seed=7,
        )

    try:
        completion = await with_retry(call, operation=f"extract:{deployment}", max_retries=max_retries)
    except Exception:
        LLM_CALLS.labels("extract", "error").inc()
        raise
    elapsed = time.perf_counter() - started
    latency_ms = round(elapsed * 1000)
    LLM_CALLS.labels("extract", "ok").inc()
    LLM_LATENCY.labels("extract").observe(elapsed)
    if completion.usage:
        LLM_TOKENS.labels(deployment, "prompt").inc(completion.usage.prompt_tokens)
        LLM_TOKENS.labels(deployment, "completion").inc(completion.usage.completion_tokens)
    message = completion.choices[0].message
    if message.refusal or message.parsed is None:
        log_event(logger, "extraction_refused", level=logging.ERROR, deployment=deployment)
        raise ExtractionError(message.refusal or "Model returned no structured output")

    usage = TokenUsage(
        completion.usage.prompt_tokens if completion.usage else 0,
        completion.usage.completion_tokens if completion.usage else 0,
    )
    prompt_version = f"{system.id}+{user.id}"
    log_event(
        logger, "extraction_done", deployment=deployment, model_version=completion.model,
        prompt_version=prompt_version, latency_ms=latency_ms,
        prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens,
        uncertain_fields=message.parsed.uncertain_fields,
    )
    return ExtractionResult(
        response=ExtractionResponse.model_validate(message.parsed.model_dump()),
        deployment=deployment, model_version=completion.model, prompt_version=prompt_version,
        latency_ms=latency_ms, usage=usage,
    )
