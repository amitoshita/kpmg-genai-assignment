"""Thin wrapper around chat completions: retries, a concurrency cap, usage accounting, logging."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from openai import AsyncAzureOpenAI
from openai.types.chat import ChatCompletionMessage

from shared.logging import log_event
from shared.retry import with_retry

logger = logging.getLogger(__name__)


@dataclass
class UsageMeter:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class LLM:
    client: AsyncAzureOpenAI
    deployment: str
    max_retries: int
    semaphore: asyncio.Semaphore  # caps concurrent Azure calls per worker (protects the rate limit)

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        meter: UsageMeter,
        operation: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        temperature: float = 0.2,
    ) -> ChatCompletionMessage:
        kwargs: dict[str, Any] = {"model": self.deployment, "messages": messages, "temperature": temperature}
        if tools:
            kwargs.update(tools=tools, tool_choice=tool_choice or "auto", parallel_tool_calls=False)

        async def call():
            async with self.semaphore:
                return await self.client.chat.completions.create(**kwargs)

        started = time.perf_counter()
        completion = await with_retry(call, operation=operation, max_retries=self.max_retries)
        latency_ms = round((time.perf_counter() - started) * 1000)
        usage = completion.usage
        meter.llm_calls += 1
        meter.prompt_tokens += usage.prompt_tokens if usage else 0
        meter.completion_tokens += usage.completion_tokens if usage else 0
        message = completion.choices[0].message
        log_event(
            logger, "llm_call", operation=operation, deployment=self.deployment, latency_ms=latency_ms,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            finish_reason=completion.choices[0].finish_reason,
            tool_calls=[c.function.name for c in message.tool_calls or []],
        )
        return message
