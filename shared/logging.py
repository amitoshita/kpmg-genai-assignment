"""Structured JSON logging with correlation IDs and PII masking.

Every record is one JSON object per line (console + rotating file). The current request id
lives in a contextvar, so concurrent async requests never mix their ids.
Masking runs on the final serialized line, so PII is redacted no matter which field it is in.
"""

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# 9-10 digit runs cover Israeli IDs (incl. a merged check-digit box), HMO card numbers and phones.
_PII_DIGITS = re.compile(r"(?<!\d)\d{9,10}(?!\d)")


def mask_pii(text: str) -> str:
    """Replace long digit runs with a masked form that keeps the last 2 digits."""
    return _PII_DIGITS.sub(lambda m: "*" * (len(m.group()) - 2) + m.group()[-2:], text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return mask_pii(json.dumps(payload, ensure_ascii=False, default=str))


def setup_logging(level: str = "INFO", log_dir: Path | None = None, filename: str = "app.jsonl") -> None:
    """Configure the root logger once. Safe to call repeatedly."""
    root = logging.getLogger()
    if getattr(root, "_kpmg_configured", False):
        return
    root.setLevel(level.upper())
    formatter = JsonFormatter()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / filename, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    # Third-party HTTP libraries log full URLs/headers at INFO; keep them quiet.
    for noisy in ("httpx", "httpx2", "httpcore", "azure", "openai", "urllib3", "aiohttp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._kpmg_configured = True  # type: ignore[attr-defined]


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: Any) -> None:
    """Log a named event with structured fields, e.g. log_event(log, "llm_call", tokens=120)."""
    logger.log(level, event, extra={"fields": fields})
