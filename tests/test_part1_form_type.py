"""Out-of-scope documents: the output schema targets form 283, so anything else must be flagged, not crash.

Fixtures are real Document Intelligence output for part1/eval/samples/non283_*.pdf
(built by part1/eval/make_non283_samples.py): page 2 of a sample (instructions only, but it carries
the "בל/283" footer) and an unrelated invoice.
"""

import hashlib
import json
import re
from types import SimpleNamespace

import pytest

from part1.app import render_report
from part1.layout import checkbox_labels
from part1.messages import localize
from part1.ocr import OcrResult
from part1.pipeline import ExtractionPipeline
from part1.schema import ExtractionResponse, Form283, leaf_paths
from part1.validation import detect_form_283, validate
from tests.conftest import FIXTURES, load_ocr

NON_283 = ("non283_instructions", "non283_invoice")


def load_non283(name: str) -> OcrResult:
    return OcrResult.from_dict(json.loads((FIXTURES / f"ocr_{name}.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize("name", ["ex1", "ex2", "ex3", "ex1_jpg200_rot2"])
def test_real_samples_are_recognised_as_form_283(name):
    result = detect_form_283(load_ocr(name))
    assert result["is_form_283"] and len(result["markers_found"]) == 3


def test_instructions_page_with_only_the_footer_marker_is_rejected():
    result = detect_form_283(load_non283("non283_instructions"))
    assert result == {"is_form_283": False, "markers_found": ["form_number"]}


def test_unrelated_document_is_rejected():
    assert detect_form_283(load_non283("non283_invoice")) == {"is_form_283": False, "markers_found": []}


@pytest.mark.parametrize("name", NON_283)
def test_checkbox_geometry_has_nothing_to_decide(name):
    assert checkbox_labels(load_non283(name)) == []


class FakeCompletions:
    def __init__(self, form: dict):
        self.form = form

    async def parse(self, **kwargs):
        parsed = ExtractionResponse(form=Form283.model_validate(self.form), uncertain_fields=[])
        message = SimpleNamespace(parsed=parsed, refusal=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], model="fake",
                               usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))


def _pipeline_on_fixture(name: str, llm_form: dict, tmp_path) -> tuple:
    pdf = f"%PDF-fake {name}".encode()
    (tmp_path / f"{hashlib.sha256(pdf).hexdigest()[:24]}.json").write_text(
        (FIXTURES / f"ocr_{name}.json").read_text(encoding="utf-8"), encoding="utf-8")
    fake = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions(llm_form)))
    return ExtractionPipeline(None, fake, max_retries=0, ocr_cache_dir=tmp_path), pdf


@pytest.mark.parametrize("name", NON_283)
async def test_pipeline_on_non_283_returns_empty_fields_and_the_warning(name, tmp_path):
    pipeline, pdf = _pipeline_on_fixture(name, Form283.empty().model_dump(), tmp_path)
    result = await pipeline.run(pdf, "fake")
    assert set(leaf_paths(result.form.model_dump()).values()) == {""}
    report = result.validation.to_dict()
    assert report["status"] == "not form 283"
    assert any(i["code"] == "not_form_283" and i["field"] == "document" for i in report["issues"])
    assert {n.kind for n in result.notes} == {"checkbox_fallback"}  # nothing forced from geometry


async def test_hallucinated_values_on_a_non_283_document_are_flagged(tmp_path):
    form = Form283.empty().model_dump()
    form.update(lastName="Northwind", gender="זכר", idNumber="482124001")
    form["dateOfInjury"] = {"day": "05", "month": "11", "year": "2024"}
    pipeline, pdf = _pipeline_on_fixture("non283_invoice", form, tmp_path)
    result = await pipeline.run(pdf, "fake")
    report = result.validation.to_dict()
    assert report["status"] == "not form 283"
    codes = {(i["field"], i["code"]) for i in report["issues"]}
    assert ("document", "not_form_283") in codes
    assert ("idNumber", "value_not_in_ocr") in codes  # digits that are not on the page are flagged too
    assert ("gender", "checkbox_fallback") in codes   # no boxes on the page: the model's value stays, flagged


def test_warning_is_localised_and_shown_as_a_banner():
    report = validate(Form283.empty(), ocr=load_non283("non283_invoice")).to_dict()
    issue = next(i for i in report["issues"] if i["code"] == "not_form_283")
    he_text = re.sub(r"<[^>]+>", "", localize(issue, "he"))
    assert "טופס 283" in he_text and "{" not in he_text
    he, en = render_report(report, None, "he"), render_report(report, None, "en")
    def visible(x: str) -> str:
        return re.sub(r"<[^>]+>", "", x)

    assert 'class="alert-banner"' in he and "לא טופס 283" in visible(he)
    assert '<bdi dir="ltr" class="keep">283</bdi>' in he  # the number is an isolated island
    assert "This does not look like form 283" in visible(en) and "Not form 283" in visible(en)


def test_real_sample_has_no_banner():
    data = json.loads((FIXTURES.parent.parent / "part1" / "eval" / "ground_truth" / "283_ex1.json").read_text("utf-8"))
    report = validate(data, ocr=load_ocr("ex1")).to_dict()
    assert report["form_type"]["is_form_283"] and 'alert-banner' not in render_report(report, None, "he")
