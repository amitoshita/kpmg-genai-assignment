"""Monitoring: Prometheus metrics (GET /metrics) and an in-process summary (GET /v1/stats).

Metrics live on a dedicated registry and are per process. With several uvicorn workers, either
scrape each worker or switch prometheus_client to multiprocess mode (PROMETHEUS_MULTIPROC_DIR) so
one endpoint aggregates them; in a container platform each replica is scraped on its own.

Label values are kept low-cardinality: endpoint = route template, operation = phase name
("collection", "qa", "extract", ...), model = deployment name.
"""

import time
from collections import Counter as TallyCounter
from collections import deque
from statistics import quantiles
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

_LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 20, 30, 60)

HTTP_REQUESTS = Counter(
    "hmo_http_requests_total", "HTTP requests handled", ["endpoint", "phase", "status"], registry=REGISTRY)
HTTP_LATENCY = Histogram(
    "hmo_http_request_duration_seconds", "HTTP request latency", ["endpoint"], buckets=_LATENCY_BUCKETS,
    registry=REGISTRY)
LLM_CALLS = Counter("llm_calls_total", "Chat-completion calls", ["operation", "outcome"], registry=REGISTRY)
LLM_LATENCY = Histogram(
    "llm_call_duration_seconds", "Chat-completion latency incl. retries", ["operation"], buckets=_LATENCY_BUCKETS,
    registry=REGISTRY)
LLM_TOKENS = Counter("llm_tokens_total", "Tokens used", ["model", "kind"], registry=REGISTRY)
AZURE_RETRIES = Counter(
    "azure_retries_total", "Retried Azure calls (transient errors)", ["operation", "error_type"], registry=REGISTRY)
AZURE_FAILURES = Counter(
    "azure_failures_total", "Azure calls that failed after retries", ["operation", "error_type"], registry=REGISTRY)
COLLECTION_REJECTED = Counter(
    "collection_rejected_fields_total", "Values rejected by server-side validation", ["field"], registry=REGISTRY)
QA_ANSWERS = Counter(
    "qa_answers_total", "Q&A turns by outcome (routed = grounded in catalog records)", ["outcome"],
    registry=REGISTRY)


def operation_name(operation: str) -> str:
    """'qa:qa.v4' -> 'qa', 'smoke:chat:gpt-4o' -> 'smoke' (keeps label cardinality low)."""
    return operation.split(":", 1)[0]


class RuntimeStats:
    """Human-oriented summary since process start; latency percentiles over the last `window` requests."""

    def __init__(self, window: int = 10_000) -> None:
        self.started = time.time()
        self.requests = 0
        self.by_status_class: TallyCounter[str] = TallyCounter()
        self.latencies_ms: deque[float] = deque(maxlen=window)

    def record(self, status: int, latency_ms: float) -> None:
        self.requests += 1
        self.by_status_class[f"{status // 100}xx"] += 1
        self.latencies_ms.append(latency_ms)

    def snapshot(self) -> dict[str, Any]:
        lat = list(self.latencies_ms)
        if len(lat) >= 2:
            cuts = quantiles(lat, n=100, method="inclusive")
            p50, p95 = round(cuts[49]), round(cuts[94])
        else:
            p50 = p95 = round(lat[0]) if lat else None
        errors = self.by_status_class.get("5xx", 0)

        def total(counter: Counter) -> float:
            return sum(s.value for m in counter.collect() for s in m.samples if s.name.endswith("_total"))

        def tokens(kind: str) -> int:
            return int(sum(s.value for m in LLM_TOKENS.collect() for s in m.samples
                           if s.name.endswith("_total") and s.labels.get("kind") == kind))

        def outcome(name: str) -> int:
            return int(sum(s.value for m in QA_ANSWERS.collect() for s in m.samples
                           if s.name.endswith("_total") and s.labels.get("outcome") == name))

        return {
            "uptime_s": round(time.time() - self.started),
            "requests": self.requests,
            "by_status": dict(sorted(self.by_status_class.items())),
            "error_rate": round(errors / self.requests, 4) if self.requests else 0.0,
            "latency_ms": {"p50": p50, "p95": p95, "window": len(lat)},
            "llm_calls": int(total(LLM_CALLS)),
            "tokens": {"prompt": tokens("prompt"), "completion": tokens("completion")},
            "azure_retries": int(total(AZURE_RETRIES)),
            "azure_failures": int(total(AZURE_FAILURES)),
            "collection_rejected_fields": int(total(COLLECTION_REJECTED)),
            "qa_answers": {"routed": outcome("routed"), "off_kb": outcome("off_kb"),
                           "profile_change": outcome("profile_change")},
        }
