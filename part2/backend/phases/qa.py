"""Phase 2: grounded Q&A over the knowledge base for the user's HMO and tier.

Flow per message (2 LLM calls + 1 embedding call):
1. The model must call `search_services`, routing the question to exact catalog entries
   (category/service enums) and writing a short Hebrew keyword query. This handles English
   questions and follow-ups, and compensates for ada-002's weak Hebrew similarity.
2. The server retrieves: hard filter to the user's HMO and tier (all tiers of that HMO only
   if `compare_tiers`), then the named services/categories, then cosine ranking.
3. The model answers from the returned records only, with category, service and contact details.
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from part2.backend.kb.index import Hit, KnowledgeIndex, embed_texts
from part2.backend.llm import LLM, UsageMeter
from part2.backend.models import ChatMessage, Contact, Source, UserProfile
from part2.backend.validators import TIERS
from shared.logging import log_event
from shared.prompts import load_prompt

logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
TOP_K = 8
MAX_SEARCHES = 2


@dataclass
class QaResult:
    reply: str
    sources: list[Source] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)


def search_tool(index: KnowledgeIndex) -> dict[str, Any]:
    categories = sorted(index.categories)
    services = sorted({c.service for c in index.chunks if c.service})
    return {
        "type": "function",
        "function": {
            "name": "search_services",
            "description": "Search the knowledge base for the user's fund and tier.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Short Hebrew keyword query"},
                    "categories": {"type": "array", "items": {"type": "string", "enum": categories}},
                    "services": {"type": "array", "items": {"type": "string", "enum": services}},
                    "compare_tiers": {
                        "type": "boolean",
                        "description": "true only if the user asks about or compares other tiers of their fund",
                    },
                },
                "required": ["query", "categories", "services", "compare_tiers"],
                "additionalProperties": False,
            },
        },
    }


def catalog_text(index: KnowledgeIndex) -> str:
    return "\n".join(
        f"- {name}: {', '.join(cat.services)}" for name, cat in sorted(index.categories.items())
    )


async def retrieve(
    index: KnowledgeIndex, llm: LLM, embedding_deployment: str, *, profile: UserProfile, args: dict[str, Any],
    meter: UsageMeter,
) -> tuple[list[Hit], bool]:
    """Return (hits, routed). routed=False means no catalog entry matched; hits are only nearest neighbours."""
    tiers = TIERS if args.get("compare_tiers") else (profile.tier,)
    services = set(args.get("services") or [])
    categories = set(args.get("categories") or []) | {
        c.category for c in index.chunks if c.service in services
    }
    query = (args.get("query") or "").strip() or " ".join(services | categories) or "שירותים"
    vectors, tokens = await embed_texts(llm.client, embedding_deployment, [query], max_retries=llm.max_retries)
    meter.prompt_tokens += tokens
    hits = index.search(vectors[0], hmo=profile.hmo, tiers=tiers, top_k=len(index.chunks))

    if services:
        # Routed to exact services: return every tier-filtered record of those services.
        chosen = [h for h in hits if h.chunk.service in services]
    elif categories:
        chosen = [h for h in hits if h.chunk.category in categories][:TOP_K]
    else:
        chosen = hits[:TOP_K]  # nothing matched in the catalog: semantic neighbours, for the model to judge
    overviews = [h for h in hits if h.chunk.kind == "overview" and h.chunk.category in categories]
    result = chosen + [o for o in overviews if o not in chosen]
    routed = bool(services or categories)
    log_event(logger, "retrieval", query=query, services=sorted(services), categories=sorted(categories),
              tiers=list(tiers), routed=routed,
              hits=[{"id": h.chunk.id, "score": round(h.score, 3)} for h in result])
    return result, routed


def _tool_payload(index: KnowledgeIndex, profile: UserProfile, hits: list[Hit]) -> dict[str, Any]:
    categories = list(dict.fromkeys(h.chunk.category for h in hits))
    contacts = [index.contact(c, profile.hmo) for c in categories]
    return {
        "user_hmo": profile.hmo,
        "user_tier": profile.tier,
        "records": [
            {"category": h.chunk.category, "service": h.chunk.service, "tier": h.chunk.tier, "benefit": h.chunk.benefit}
            for h in hits if h.chunk.kind == "benefit"
        ],
        "category_overviews": [h.chunk.text for h in hits if h.chunk.kind == "overview"],
        "contacts": [c.__dict__ for c in contacts if c],
        "note": "Only the user's fund is included. If these records do not answer the question, say it is not covered.",
    }


async def run_qa(
    *,
    llm: LLM,
    index: KnowledgeIndex,
    embedding_deployment: str,
    profile: UserProfile,
    history: list[ChatMessage],
    message: str,
    meter: UsageMeter,
) -> QaResult:
    prompt = load_prompt(PROMPT_DIR, "qa")
    system = prompt.render(
        name=f"{profile.first_name} {profile.last_name}", hmo=profile.hmo or "", tier=profile.tier or "",
        gender=profile.gender or "",
        catalog=catalog_text(index),
    )
    tool = search_tool(index)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages += [m.model_dump() for m in history]
    messages.append({"role": "user", "content": message})

    cited_hits: list[Hit] = []  # only hits from searches routed to catalog entries are surfaced as sources
    for n in range(MAX_SEARCHES + 1):
        # First call must search; afterwards the model may search once more or answer.
        choice: Any = {"type": "function", "function": {"name": "search_services"}} if n == 0 else (
            "auto" if n < MAX_SEARCHES else "none")
        reply = await llm.complete(messages, meter=meter, operation=f"qa:{prompt.id}", tools=[tool],
                                   tool_choice=choice)
        if not reply.tool_calls:
            break
        messages.append(reply.model_dump(include={"role", "content", "tool_calls"}, exclude_none=True))
        for call in reply.tool_calls:
            args = json.loads(call.function.arguments or "{}")
            hits, routed = await retrieve(index, llm, embedding_deployment, profile=profile, args=args, meter=meter)
            if routed:
                cited_hits += [h for h in hits if h not in cited_hits]
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(_tool_payload(index, profile, hits), ensure_ascii=False)})

    benefit_hits = [h for h in cited_hits if h.chunk.kind == "benefit"]
    sources = [
        Source(category=h.chunk.category, service=h.chunk.service, hmo=h.chunk.hmo, tier=h.chunk.tier,
               benefit=h.chunk.benefit, score=round(h.score, 4))
        for h in benefit_hits
    ]
    categories = list(dict.fromkeys(h.chunk.category for h in benefit_hits))
    contacts = [Contact(**c.__dict__) for c in (index.contact(cat, profile.hmo) for cat in categories) if c]
    return QaResult(reply.content or "", sources, contacts)
