"""Embedding index over the parsed knowledge base, with metadata filtering.

Chunking follows the structure rather than character windows:
* one `benefit` chunk per (category, service, HMO, tier): 324 small, self-contained facts;
* one `overview` chunk per category (intro + list of services), HMO/tier = "all".

Every chunk carries its metadata, so retrieval first filters to the user's HMO and tier (a
hard guarantee that another HMO's or tier's benefit can't be retrieved) and only then ranks
by cosine similarity. With ~330 chunks a numpy matrix product is exact and takes well under
a millisecond, so no vector database is needed (see README for how this scales).

Embeddings are computed once with ada-002 and cached on disk, keyed by a hash of the
deployment name and all chunk texts; any change to the HTML or chunk format re-embeds.
"""

import hashlib
import io
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from openai import AsyncAzureOpenAI

from part2.backend.kb.parser import BenefitRecord, Category, ContactInfo
from shared.logging import log_event
from shared.metrics import LLM_TOKENS
from shared.retry import with_retry
from shared.text import atomic_write_bytes

logger = logging.getLogger(__name__)
ALL = "all"
EMBED_BATCH = 100


@dataclass(frozen=True)
class Chunk:
    id: str
    kind: str  # "benefit" | "overview"
    category: str
    service: str
    hmo: str
    tier: str
    text: str  # what gets embedded (and shown to the answering model)
    benefit: str = ""


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def _benefit_chunk(r: BenefitRecord) -> Chunk:
    description = f" ({r.service_description})" if r.service_description else ""
    text = f"{r.category} | {r.service}{description} | קופה: {r.hmo} | מסלול: {r.tier} | {r.benefit}"
    return Chunk(r.id, "benefit", r.category, r.service, r.hmo, r.tier, text, r.benefit)


def _overview_chunk(c: Category) -> Chunk:
    services = "; ".join(f"{s}: {d}" if d else s for s, d in c.services.items())
    text = f"{c.name} | {c.intro} | שירותים: {services}"
    return Chunk(f"{c.name}|overview", "overview", c.name, "", ALL, ALL, text)


def build_chunks(categories: list[Category]) -> list[Chunk]:
    chunks = [_overview_chunk(c) for c in categories]
    chunks += [_benefit_chunk(r) for c in categories for r in c.benefits]
    return chunks


async def embed_texts(
    client: AsyncAzureOpenAI, deployment: str, texts: list[str], *, max_retries: int,
) -> tuple[np.ndarray, int]:
    """Embed texts in batches; returns (L2-normalised float32 matrix, total tokens)."""
    vectors: list[list[float]] = []
    tokens = 0
    for start in range(0, len(texts), EMBED_BATCH):
        batch = texts[start:start + EMBED_BATCH]

        async def call(batch: list[str] = batch):
            return await client.embeddings.create(model=deployment, input=batch)

        response = await with_retry(call, operation="embeddings", max_retries=max_retries)
        vectors += [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
        used = response.usage.total_tokens if response.usage else 0
        tokens += used
        LLM_TOKENS.labels(deployment, "prompt").inc(used)
    matrix = np.asarray(vectors, dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix, tokens


class KnowledgeIndex:
    def __init__(self, categories: list[Category], chunks: list[Chunk], matrix: np.ndarray) -> None:
        if len(chunks) != matrix.shape[0]:
            raise ValueError("chunks and embedding matrix are misaligned")
        self.categories = {c.name: c for c in categories}
        self.chunks = chunks
        self.matrix = matrix
        self._hmo = np.array([c.hmo for c in chunks])
        self._tier = np.array([c.tier for c in chunks])

    @classmethod
    async def build(
        cls,
        categories: list[Category],
        client: AsyncAzureOpenAI,
        deployment: str,
        *,
        cache_dir: Path,
        max_retries: int,
    ) -> "KnowledgeIndex":
        chunks = build_chunks(categories)
        digest = hashlib.sha256(json.dumps([deployment, [c.text for c in chunks]], ensure_ascii=False).encode())
        cache_file = cache_dir / f"embeddings-{digest.hexdigest()[:16]}.npy"
        started = time.perf_counter()
        if cache_file.exists():
            matrix, tokens, cached = np.load(cache_file), 0, True
        else:
            matrix, tokens = await embed_texts(client, deployment, [c.text for c in chunks], max_retries=max_retries)
            buffer = io.BytesIO()
            np.save(buffer, matrix)
            atomic_write_bytes(cache_file, buffer.getvalue())  # safe with several workers starting at once
            cached = False
        log_event(logger, "kb_index_ready", chunks=len(chunks), categories=len(categories), cached=cached,
                  embedding_tokens=tokens, latency_ms=round((time.perf_counter() - started) * 1000))
        return cls(categories, chunks, matrix)

    def search(self, query_vector: np.ndarray, *, hmo: str, tiers: tuple[str, ...], top_k: int) -> list[Hit]:
        """Cosine top-k among chunks of this HMO and these tiers (plus HMO-neutral overview chunks)."""
        mask = ((self._hmo == hmo) & np.isin(self._tier, tiers)) | (self._hmo == ALL)
        candidates = np.flatnonzero(mask)
        if candidates.size == 0:
            return []
        q = query_vector / np.linalg.norm(query_vector)
        scores = self.matrix[candidates] @ q
        order = np.argsort(-scores)[:top_k]
        return [Hit(self.chunks[candidates[i]], float(scores[i])) for i in order]

    def contact(self, category: str, hmo: str) -> ContactInfo | None:
        cat = self.categories.get(category)
        return cat.contacts.get(hmo) if cat else None

    @property
    def stats(self) -> dict[str, int | list[str]]:
        return {
            "categories": sorted(self.categories),
            "chunks": len(self.chunks),
            "benefit_records": sum(c.kind == "benefit" for c in self.chunks),
        }
