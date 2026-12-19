import json
from pathlib import Path

import pytest

from part1.ocr import OcrResult

FIXTURES = Path(__file__).parent / "fixtures"


def load_ocr(name: str) -> OcrResult:
    """Real Document Intelligence output for a sample form (page 1), captured once."""
    return OcrResult.from_dict(json.loads((FIXTURES / f"ocr_283_{name}.json").read_text(encoding="utf-8")))


@pytest.fixture(params=["ex1", "ex2", "ex3"])
def sample_ocr(request) -> tuple[str, OcrResult]:
    return request.param, load_ocr(request.param)
