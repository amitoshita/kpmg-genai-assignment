"""Negative controls for the Q&A eval checker (a 100% score only means something if checks can fail),
plus the server-side link sanitizer."""

from pathlib import Path

import numpy as np
import pytest

from part2.backend.kb.index import KnowledgeIndex, build_chunks
from part2.backend.kb.parser import load_knowledge_base
from part2.backend.phases.qa import sanitize_links
from part2.eval.run_qa_eval import check_turn, has_fact, main_facts
from tests.part2_fakes import fake_vector

KB_DIR = Path(__file__).resolve().parent.parent / "phase2_data"
PROFILE = {"hmo": "מאוחדת", "tier": "כסף"}
URL = "https://www.meuhedet.co.il/dental-care"


@pytest.fixture(scope="module")
def index():
    categories = load_knowledge_base(KB_DIR)
    chunks = build_chunks(categories)
    matrix = np.asarray([fake_vector(c.text) for c in chunks], dtype=np.float32)
    return KnowledgeIndex(categories, chunks, matrix / np.linalg.norm(matrix, axis=1, keepdims=True))


def body(reply: str, sources=(("סתימות", "מאוחדת", "כסף"),), phase="qa") -> dict:
    return {"reply": reply, "phase": phase, "user_profile": PROFILE,
            "sources": [{"service": s, "hmo": h, "tier": t} for s, h, t in sources]}


FILLINGS = {"message": "כמה הנחה על סתימות?", "services": ["סתימות"]}
GOOD = f"במסלול כסף של מאוחדת: 45% הנחה על סתימות. 3833* שלוחה 2, [{URL}]({URL})"


def test_correct_answer_passes_every_check(index):
    checks = check_turn(FILLINGS, body(GOOD), 200, index, PROFILE)
    assert checks == {"http_ok": True, "urls_from_kb": True, "isolation": True, "routing": True, "facts": True,
                      "contact": True}


@pytest.mark.parametrize(
    ("reply", "sources", "failing"),
    [
        (GOOD.replace("45%", "75%"), None, "facts"),                     # gold tier's figure
        (GOOD.replace("שלוחה 2", "שלוחה 1"), None, "contact"),            # Maccabi's extension
        (GOOD, (("סתימות", "מכבי", "כסף"),), "isolation"),                 # another HMO's record cited
        (GOOD, (("טיפולי שורש", "מאוחדת", "כסף"),), "routing"),            # wrong service retrieved
        (GOOD.replace(URL, "https://example.com/x"), None, "urls_from_kb"),  # invented URL
    ],
)
def test_each_check_can_fail(index, reply, sources, failing):
    b = body(reply) if sources is None else body(reply, sources)
    assert check_turn(FILLINGS, b, 200, index, PROFILE)[failing] is False


def test_off_kb_checks_fail_when_the_bot_answers_anyway(index):
    turn = {"message": "פיזיותרפיה?", "off_kb": True}
    answered = check_turn(turn, body("יש לך 45% הנחה"), 200, index, PROFILE)
    assert answered["off_kb_no_sources"] is False and answered["off_kb_says_not_covered"] is False
    declined = check_turn(turn, body("המאגר אינו כולל מידע על פיזיותרפיה.", sources=()), 200, index, PROFILE)
    assert declined["off_kb_no_sources"] and declined["off_kb_says_not_covered"]


def test_fact_extraction_uses_the_main_clause():
    assert main_facts("70% הנחה עד 1000 ₪, החלפה כל שנתיים") == ["70", "1000"]
    assert main_facts("חינם פעמיים בשנה, תור תוך 5 ימים") == ["<free>"]
    assert has_fact("You get it for free twice a year", "<free>")
    assert has_fact("up to 1,000 ₪", "1000") and not has_fact("150%", "50")


def test_sanitize_links_shows_kb_urls_verbatim_and_drops_unknown_ones():
    text, removed = sanitize_links(
        f"See the [Rambam Complementary Medicine page]({URL}) or [this]({'https://evil.test/a'}).", {URL})
    assert f"[{URL}]({URL})" in text and "Rambam" not in text
    assert "evil.test" not in text and "this" in text and removed == ["https://evil.test/a"]
