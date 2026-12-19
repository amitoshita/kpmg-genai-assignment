from pathlib import Path

import numpy as np
import pytest

from part2.backend.kb.index import KnowledgeIndex, build_chunks
from part2.backend.kb.parser import HMOS, TIERS, KnowledgeBaseError, load_knowledge_base, parse_html
from tests.part2_fakes import FakeOpenAI, fake_vector

KB_DIR = Path(__file__).resolve().parent.parent / "phase2_data"


@pytest.fixture(scope="module")
def categories():
    return load_knowledge_base(KB_DIR)


def test_structure_counts(categories):
    assert len(categories) == 6
    assert all(len(c.services) == 6 for c in categories)
    assert sum(len(c.benefits) for c in categories) == 6 * 6 * 3 * 3 == 324


def test_category_comes_from_html_not_file_name(categories):
    by_file = {c.source_file: c.name for c in categories}
    assert by_file["dentel_services.html"] == "מרפאות שיניים"
    assert by_file["pragrency_services.html"] == "הריון"


EXPECTED_EXTENSIONS = {
    "מרפאות שיניים": ("1", "2", "3"), "אופטומטריה": ("4", "5", "6"), "סדנאות בריאות": ("7", "8", "9"),
    "רפואה משלימה (רפואה אלטרנטיבית)": ("10", "11", "12"), "מרפאות תקשורת": ("13", "14", "15"),
    "הריון": ("16", "17", "18"),
}


def test_contacts_per_category_and_hmo(categories):
    for c in categories:
        assert tuple(c.contacts[h].extension for h in HMOS) == EXPECTED_EXTENSIONS[c.name]
        for h in HMOS:
            assert c.contacts[h].url.startswith("https://")
            assert "שלוחה" in c.contacts[h].phones


def test_values_kept_verbatim_even_when_inconsistent(categories):
    dental = next(c for c in categories if c.name == "מרפאות שיניים")
    cosmetic = {(b.hmo, b.tier): b.benefit for b in dental.benefits if b.service == "טיפולים קוסמטיים"}
    # Clalit bronze (20%) is better than Clalit silver (15%) in the source; we keep it as written.
    assert cosmetic[("כללית", "ארד")] == "20% הנחה"
    assert cosmetic[("כללית", "כסף")] == "15% הנחה"
    assert cosmetic[("מכבי", "זהב")] == "40% הנחה, כולל הלבנה"


def test_no_stray_citation_text(categories):
    texts = [c.intro for c in categories] + [b.benefit for c in categories for b in c.benefits]
    assert not any("Citations" in t or "ppl-ai-file-upload" in t for t in texts)


def test_every_service_has_its_description(categories):
    assert all(b.service_description for c in categories for b in c.benefits)


def test_malformed_html_rejected():
    with pytest.raises(KnowledgeBaseError):
        parse_html("<h2>x</h2><p>no table</p>", "bad.html")
    with pytest.raises(KnowledgeBaseError):
        parse_html("<h2>x</h2><table><tr><th>שירות</th><th>מכבי</th></tr></table>", "bad.html")


# --- index & retrieval ------------------------------------------------------------------


@pytest.fixture(scope="module")
def index(categories):
    chunks = build_chunks(categories)
    matrix = np.asarray([fake_vector(c.text) for c in chunks], dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return KnowledgeIndex(categories, chunks, matrix)


@pytest.mark.parametrize("hmo", HMOS)
@pytest.mark.parametrize("tier", TIERS)
def test_metadata_filter_never_leaks_other_hmo_or_tier(index, hmo, tier):
    hits = index.search(np.asarray(fake_vector("סתימות")), hmo=hmo, tiers=(tier,), top_k=1000)
    benefits = [h for h in hits if h.chunk.kind == "benefit"]
    assert len(benefits) == 36
    assert all(h.chunk.hmo == hmo and h.chunk.tier == tier for h in benefits)
    assert sum(h.chunk.kind == "overview" for h in hits) == 6  # HMO-neutral overviews are always eligible


def test_compare_tiers_widens_to_all_tiers_of_same_hmo_only(index):
    hits = index.search(np.asarray(fake_vector("q")), hmo="מכבי", tiers=TIERS, top_k=1000)
    assert {h.chunk.tier for h in hits if h.chunk.kind == "benefit"} == set(TIERS)
    assert {h.chunk.hmo for h in hits if h.chunk.kind == "benefit"} == {"מכבי"}


def test_exact_text_query_ranks_its_chunk_first(index):
    target = next(c for c in index.chunks if c.service == "סתימות" and c.hmo == "מכבי" and c.tier == "זהב")
    hits = index.search(np.asarray(fake_vector(target.text)), hmo="מכבי", tiers=("זהב",), top_k=3)
    assert hits[0].chunk == target and hits[0].score == pytest.approx(1.0, abs=1e-5)


async def test_embeddings_are_cached_on_disk(categories, tmp_path):
    client = FakeOpenAI()
    first = await KnowledgeIndex.build(categories, client, "emb", cache_dir=tmp_path, max_retries=0)
    calls_after_first = client.embedding_calls
    second = await KnowledgeIndex.build(categories, client, "emb", cache_dir=tmp_path, max_retries=0)
    assert calls_after_first == 4  # 330 chunks in batches of 100
    assert client.embedding_calls == calls_after_first  # served from cache
    assert np.allclose(first.matrix, second.matrix)
    other_model = await KnowledgeIndex.build(categories, client, "emb-2", cache_dir=tmp_path, max_retries=0)
    assert client.embedding_calls > calls_after_first and other_model.matrix.shape == first.matrix.shape
