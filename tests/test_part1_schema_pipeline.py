"""Schema compliance against the README, strict-schema compatibility, and the pipeline with fake Azure clients."""

import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai.lib._pydantic import to_strict_json_schema

from part1.extractor import build_messages
from part1.pipeline import ExtractionPipeline, UnsupportedFileError, detect_file_type
from part1.schema import ExtractionResponse, Form283, leaf_paths
from shared.prompts import load_prompt
from tests.conftest import FIXTURES, load_ocr

README = Path(__file__).resolve().parent.parent / "ASSIGNMENT.md"
PROMPT_DIR = Path(__file__).resolve().parent.parent / "part1" / "prompts"


def _readme_schema() -> dict:
    """The first ```json block in the assignment README is the required English output format."""
    block = re.search(r"```json\n(.*?)```", README.read_text(encoding="utf-8"), re.S).group(1)
    return json.loads(block)


def _key_tree(obj):
    return {k: _key_tree(v) for k, v in obj.items()} if isinstance(obj, dict) else None


def test_output_keys_nesting_and_order_match_readme_exactly():
    ours = Form283.empty().model_dump()
    theirs = _readme_schema()
    assert _key_tree(ours) == _key_tree(theirs)
    assert list(leaf_paths(ours)) == list(leaf_paths(theirs))  # same order too
    assert set(leaf_paths(ours).values()) == {""}


def test_strict_schema_requires_every_field_and_forbids_extras():
    schema = to_strict_json_schema(ExtractionResponse)
    form_def = schema["$defs"]["Form283"]
    assert form_def["additionalProperties"] is False
    assert set(form_def["required"]) == set(Form283.model_fields)


def test_prompt_contains_all_three_ocr_views():
    messages = build_messages(
        load_ocr("ex1"), load_prompt(PROMPT_DIR, "extract_283_system"), load_prompt(PROMPT_DIR, "extract_283_user"),
    )
    user = messages[1]["content"]
    assert "LAYOUT ROWS" in user and "CHECKBOXES" in user and "MARKDOWN" in user
    assert '☒ SELECTED: "מאוחדת"' in user


@pytest.mark.parametrize(
    ("data", "kind"), [(b"%PDF-1.7", "pdf"), (b"\xff\xd8\xff\xe0", "jpg"), (b"\x89PNG\r\n", "png")]
)
def test_detect_file_type(data, kind):
    assert detect_file_type(data) == kind


def test_unsupported_file_rejected():
    with pytest.raises(UnsupportedFileError):
        detect_file_type(b"PK\x03\x04 docx")


# --- Pipeline with fake clients -------------------------------------------------------


class FakeCompletions:
    def __init__(self, parsed: ExtractionResponse):
        self.parsed = parsed
        self.calls = 0

    async def parse(self, **kwargs):
        self.calls += 1
        assert kwargs["response_format"] is ExtractionResponse and kwargs["temperature"] == 0
        message = SimpleNamespace(parsed=self.parsed, refusal=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], model="fake-4o",
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
        )


async def test_pipeline_runs_with_cached_ocr_and_postprocesses(tmp_path):
    pdf = b"%PDF-1.7 fake ex1"
    # Pre-populate the OCR cache so the fake DI client is never called.
    cache_name = f"{hashlib.sha256(pdf).hexdigest()[:24]}.json"
    (tmp_path / cache_name).write_text((FIXTURES / "ocr_283_ex1.json").read_text(encoding="utf-8"), encoding="utf-8")

    llm_form = Form283.empty().model_dump()
    llm_form.update(idNumber="8775245631", mobilePhone="6502474947", gender="נקבה")  # wrong gender on purpose
    completions = FakeCompletions(ExtractionResponse(form=Form283.model_validate(llm_form), uncertain_fields=[]))
    fake_openai = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    pipeline = ExtractionPipeline(di_client=None, openai_client=fake_openai, max_retries=0, ocr_cache_dir=tmp_path)
    result = await pipeline.run(pdf, "fake-deployment")

    assert result.ocr_cached and completions.calls == 1
    assert result.form.idNumber == "8775245631"            # kept as written
    assert result.form.mobilePhone == "0502474947"         # printed 0 restored
    assert result.form.gender == "זכר"                     # checkbox geometry wins over the model
    assert result.form.medicalInstitutionFields.healthFundMember == "מאוחדת"
    assert {n.field for n in result.notes} >= {"mobilePhone", "gender", "medicalInstitutionFields.healthFundMember"}
    assert json.loads(result.form_json())["firstName"] == ""  # Hebrew-safe JSON, schema intact


def test_unsupported_file_error_carries_a_reason_for_the_ui():
    with pytest.raises(UnsupportedFileError) as info:
        detect_file_type(b"GIF89a")
    assert info.value.reason == "file_type"
