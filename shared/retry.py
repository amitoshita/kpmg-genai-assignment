"""Async retry with exponential backoff + full jitter for Azure calls.

Retries only transient failures (timeouts, connection errors, 429, 5xx) and honours a
`Retry-After` header when the service sends one. Everything else is raised immediately.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable

import openai
from azure.core.exceptions import HttpResponseError, ServiceRequestError, ServiceResponseError

from shared.logging import log_event
from shared.metrics import AZURE_FAILURES, AZURE_RETRIES, operation_name

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
MAX_BACKOFF_S = 30.0


def _status_and_headers(exc: BaseException) -> tuple[int | None, dict[str, str]]:
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code, dict(exc.response.headers)
    if isinstance(exc, HttpResponseError):
        headers = dict(exc.response.headers) if exc.response is not None else {}
        return exc.status_code, headers
    return None, {}


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, openai.APITimeoutError | openai.APIConnectionError | asyncio.TimeoutError):
        return True
    if isinstance(exc, ServiceRequestError | ServiceResponseError):
        return True
    status, _ = _status_and_headers(exc)
    return status in RETRYABLE_STATUS


def retry_after_seconds(exc: BaseException) -> float | None:
    _, headers = _status_and_headers(exc)
    value = {k.lower(): v for k, v in headers.items()}.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def backoff_delay(attempt: int, base_s: float = 0.5) -> float:
    """Full-jitter exponential backoff: uniform(0, base * 2**attempt), capped."""
    return random.uniform(0, min(MAX_BACKOFF_S, base_s * 2**attempt))


async def with_retry[T](
    call: Callable[[], Awaitable[T]],
    *,
    operation: str,
    max_retries: int,
    base_delay_s: float = 0.5,
) -> T:
    """Run `call` and retry transient failures up to `max_retries` times."""
    attempt = 0
    while True:
        started = time.perf_counter()
        try:
            return await call()
        except Exception as exc:
            if attempt >= max_retries or not is_retryable(exc):
                AZURE_FAILURES.labels(operation_name(operation), type(exc).__name__).inc()
                log_event(
                    logger, "azure_call_failed", level=logging.ERROR, operation=operation,
                    attempt=attempt + 1, error_type=type(exc).__name__,
                )
                raise
            delay = retry_after_seconds(exc) or backoff_delay(attempt, base_delay_s)
            delay = min(delay, MAX_BACKOFF_S)
            AZURE_RETRIES.labels(operation_name(operation), type(exc).__name__).inc()
            log_event(
                logger, "azure_call_retry", level=logging.WARNING, operation=operation,
                attempt=attempt + 1, error_type=type(exc).__name__,
                elapsed_ms=round((time.perf_counter() - started) * 1000), sleep_s=round(delay, 2),
            )
            await asyncio.sleep(delay)
            attempt += 1
