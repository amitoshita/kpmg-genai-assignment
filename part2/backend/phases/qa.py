"""Phase 2: grounded Q&A over the knowledge base for the user's HMO and tier.

Flow per message (2 LLM calls + 1 embedding call):
1. The model must call `search_services`, routing the question to exact catalog entries
   (category/service enums) and writing a short Hebrew keyword query. This handles English
   questions and follow-ups, and compensates for ada-002's weak Hebrew similarity.
2. The server retrieves: hard filter to the user's HMO and tier (all tiers of that HMO only
   if `compare_tiers`), then the named services/categories, then cosine ranking.
3. The model answers from the returned records only, with category, service and contact details.

If the user wants to change a detail (e.g. "my tier is actually bronze"), the model calls
`request_profile_change` instead. The server validates and applies the change and sends the
session back to confirmation: no answer may use a detail the user has not confirmed.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from part2.backend.kb.index import Hit, KnowledgeIndex, embed_texts
from part2.backend.llm import LLM, UsageMeter
from part2.backend.models import LLM_CONTEXT_MESSAGES, ChatMessage, Contact, Source, UserProfile
from part2.backend.phases.collection import TOOLS as COLLECTION_TOOLS
from part2.backend.phases.collection import missing_labels
from part2.backend.validators import TIERS, validate_updates
from shared.logging import log_event
from shared.metrics import COLLECTION_REJECTED, QA_ANSWERS
from shared.prompts import load_prompt

logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
TOP_K = 8
MAX_SEARCHES = 2


PROFILE_CHANGE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "request_profile_change",
        "description": "The user wants to change one or more of their details (name, ID, gender, age, health "
                       "fund, card number or tier). Pass only the changed fields, exactly as the user gave them; "
                       "null for the rest.",
        "strict": True,
        "parameters": COLLECTION_TOOLS[0]["function"]["parameters"],
    },
}


@dataclass
class QaResult:
    reply: str
    profile: UserProfile
    profile_changed: bool = False  # True -> the session goes back to confirmation
    sources: list[Source] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)


_MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")


def sanitize_links(reply: str, known_urls: set[str]) -> tuple[str, list[str]]:
    """Make links trustworthy whatever the model wrote.

    A link to a KB URL is shown as the URL itself, so no invented title like "Rambam ... page" can
    appear. A link to any other URL is removed and its text kept. Returns (reply, removed URLs).
    """
    removed: list[str] = []

    def fix(match: re.Match[str]) -> str:
        text, url = match.group(1), match.group(2).rstrip(".,")
        if url in known_urls:
            return f"[{url}]({url})"
        removed.append(url)
        return text

    return _MD_LINK.sub(fix, reply), removed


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
    enforce_id_checksum: bool = False,
) -> QaResult:
    prompt = load_prompt(PROMPT_DIR, "qa")
    system = prompt.render(
        name=f"{profile.first_name} {profile.last_name}", hmo=profile.hmo or "", tier=profile.tier or "",
        gender=profile.gender or "",
        catalog=catalog_text(index),
    )
    tools = [search_tool(index), PROFILE_CHANGE_TOOL]
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages += [m.model_dump() for m in history[-LLM_CONTEXT_MESSAGES:]]
    messages.append({"role": "user", "content": message})

    cited_hits: list[Hit] = []  # only hits from searches routed to catalog entries are surfaced as sources
    changed = False
    reply = None
    for n in range(MAX_SEARCHES + 1):
        # The first call must use a tool (search, or a profile change); then the model may search once more
        # or answer. After a profile change it must answer at once: nothing is searched with unconfirmed details.
        choice: Any = "required" if n == 0 else ("auto" if n < MAX_SEARCHES and not changed else "none")
        reply = await llm.complete(messages, meter=meter, operation=f"qa:{prompt.id}", tools=tools,
                                   tool_choice=choice)
        if not reply.tool_calls:
            break
        messages.append(reply.model_dump(include={"role", "content", "tool_calls"}, exclude_none=True))
        for call in reply.tool_calls:
            args = json.loads(call.function.arguments or "{}")
            if call.function.name == "request_profile_change":
                payload = _apply_profile_change(profile, args, enforce_id_checksum)
                if payload["applied"]:
                    profile = profile.model_copy(update=payload.pop("_values"))
                    changed = True
                else:
                    payload.pop("_values")
                payload["current_details"] = profile.model_dump(exclude_none=True)
            else:
                hits, routed = await retrieve(index, llm, embedding_deployment, profile=profile, args=args,
                                              meter=meter)
                if routed:
                    cited_hits += [h for h in hits if h not in cited_hits]
                payload = _tool_payload(index, profile, hits)
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(payload, ensure_ascii=False)})

    known_urls = {c.url for cat in index.categories.values() for c in cat.contacts.values() if c.url}
    text, removed = sanitize_links((reply.content if reply else "") or "", known_urls)
    if removed:
        log_event(logger, "qa_unknown_links_removed", level=logging.WARNING, urls=removed)
    if changed:  # answers based on the old details are not shown; the user must confirm the new ones first
        QA_ANSWERS.labels("profile_change").inc()
        return QaResult(text, profile, profile_changed=True)
    # Grounded in catalog records, or no catalog match (off-KB: the model says it is not covered).
    QA_ANSWERS.labels("routed" if cited_hits else "off_kb").inc()
    benefit_hits = [h for h in cited_hits if h.chunk.kind == "benefit"]
    sources = [
        Source(category=h.chunk.category, service=h.chunk.service, hmo=h.chunk.hmo, tier=h.chunk.tier,
               benefit=h.chunk.benefit, score=round(h.score, 4))
        for h in benefit_hits
    ]
    categories = list(dict.fromkeys(h.chunk.category for h in benefit_hits))
    contacts = [Contact(**c.__dict__) for c in (index.contact(cat, profile.hmo) for cat in categories) if c]
    return QaResult(text, profile, sources=sources, contacts=contacts)


def _apply_profile_change(profile: UserProfile, args: dict[str, Any], enforce_id_checksum: bool) -> dict[str, Any]:
    accepted, errors, warnings = validate_updates(args, enforce_id_checksum=enforce_id_checksum)
    for name in errors:
        COLLECTION_REJECTED.labels(name).inc()
    applied = {k: v for k, v in accepted.items() if getattr(profile, k) != v}
    log_event(logger, "tool_request_profile_change", applied=sorted(applied), rejected=sorted(errors),
              unchanged=sorted(set(accepted) - set(applied)))
    if applied:
        instruction = ("Saved. The session now needs re-confirmation: show ALL the updated details as a short "
                       "list and ask the user to confirm. Do not answer service questions until they confirm.")
    elif errors:
        instruction = "Nothing was changed. Explain briefly why and ask for a valid value. Do not say it was updated."
    else:
        instruction = "Nothing was changed (the value is the same as before). Say so briefly."
    return {"applied": sorted(applied), "rejected": errors, "warnings": warnings,
            "still_missing": missing_labels(profile), "instruction": instruction, "_values": applied}
