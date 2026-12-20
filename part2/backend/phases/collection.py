"""Phase 1: user-detail collection, driven entirely by the LLM through function calling.

There is no scripted question flow: the model decides what to ask. The server's role is to
(1) validate every value the model extracts and return accept/reject results to it,
(2) keep the authoritative profile, which is returned to the client and sent back next turn, and
(3) gate confirmation: `confirm_user_info` succeeds only if the profile was already complete
    when this turn started (the user has seen the summary) and nothing changed this turn.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from part2.backend.llm import LLM, UsageMeter
from part2.backend.models import LLM_CONTEXT_MESSAGES, ChatMessage, UserProfile
from part2.backend.validators import PROFILE_FIELDS, validate_updates
from shared.logging import log_event
from shared.metrics import COLLECTION_REJECTED
from shared.prompts import load_prompt

logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
MAX_TOOL_ROUNDS = 4

_NULLABLE_STR = {"type": ["string", "null"]}
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "update_user_info",
            "description": "Save details the user stated or corrected in this turn. Use null for fields "
                           "the user did not mention. Pass values exactly as the user gave them.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "first_name": _NULLABLE_STR,
                    "last_name": _NULLABLE_STR,
                    "id_number": {**_NULLABLE_STR, "description": "Israeli ID, 9 digits"},
                    "gender": _NULLABLE_STR,
                    "age": {"type": ["integer", "null"]},
                    "hmo": {**_NULLABLE_STR, "description": "Health fund: מכבי / מאוחדת / כללית"},
                    "hmo_card_number": {**_NULLABLE_STR, "description": "HMO card number, 9 digits"},
                    "tier": {**_NULLABLE_STR, "description": "Membership tier: זהב / כסף / ארד"},
                },
                "required": list(PROFILE_FIELDS),
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_user_info",
            "description": "Call only when the user explicitly confirmed the full summary you showed them.",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {"confirmed": {"type": "boolean"}},
                "required": ["confirmed"],
                "additionalProperties": False,
            },
        },
    },
]

FIELD_LABELS = {
    "first_name": "first name (שם פרטי)",
    "last_name": "last name (שם משפחה)",
    "id_number": "ID number (תעודת זהות, 9 digits)",
    "gender": "gender (מגדר)",
    "age": "age (גיל, 0-120)",
    "hmo": "health fund (קופת חולים: מכבי / מאוחדת / כללית)",
    "hmo_card_number": "HMO card number (מספר כרטיס קופה, 9 digits)",
    "tier": "membership tier (מסלול: זהב / כסף / ארד)",
}


def missing_labels(profile: UserProfile) -> list[str]:
    return [FIELD_LABELS[f] for f in profile.missing()]


FALLBACK_REPLY = {
    "he": "סליחה, לא הצלחתי להשלים את הבקשה. אפשר לנסות שוב?",
    "en": "Sorry, I couldn't complete that. Could you try again?",
}


@dataclass
class CollectionResult:
    profile: UserProfile
    confirmed: bool
    reply: str


def sanitize_profile(profile: UserProfile, *, enforce_id_checksum: bool) -> UserProfile:
    """The profile comes from the client, so it is untrusted. Re-validate it and drop anything invalid."""
    raw = profile.model_dump(exclude_none=True)
    accepted, errors, _ = validate_updates(raw, enforce_id_checksum=enforce_id_checksum)
    if errors:
        log_event(logger, "client_profile_fields_dropped", level=logging.WARNING, fields=sorted(errors))
    return UserProfile(**accepted)


def _render_system(profile: UserProfile) -> tuple[str, str]:
    prompt = load_prompt(PROMPT_DIR, "collection")
    accepted = profile.model_dump(exclude_none=True)
    text = prompt.render(
        profile=json.dumps(accepted, ensure_ascii=False) if accepted else "(none yet)",
        missing="; ".join(missing_labels(profile)) or "nothing; all details collected",
    )
    return text, prompt.id


async def run_collection(
    *,
    llm: LLM,
    profile: UserProfile,
    history: list[ChatMessage],
    message: str,
    language: str,
    enforce_id_checksum: bool,
    meter: UsageMeter,
) -> CollectionResult:
    profile = sanitize_profile(profile, enforce_id_checksum=enforce_id_checksum)
    complete_at_start = not profile.missing()
    changed_this_turn = False
    confirmed = False

    system, prompt_id = _render_system(profile)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages += [m.model_dump() for m in history[-LLM_CONTEXT_MESSAGES:]]
    messages.append({"role": "user", "content": message})

    for round_no in range(MAX_TOOL_ROUNDS):
        reply = await llm.complete(messages, meter=meter, operation=f"collection:{prompt_id}", tools=TOOLS)
        if not reply.tool_calls:
            return CollectionResult(profile, confirmed, reply.content or FALLBACK_REPLY[language])

        messages.append(reply.model_dump(include={"role", "content", "tool_calls"}, exclude_none=True))
        for call in reply.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if call.function.name == "update_user_info":
                accepted, errors, warnings = validate_updates(args, enforce_id_checksum=enforce_id_checksum)
                for name in errors:
                    COLLECTION_REJECTED.labels(name).inc()
                updated = profile.model_copy(update=accepted)
                changed_this_turn |= updated != profile
                profile = updated
                result = {
                    "accepted": sorted(accepted), "rejected": errors, "warnings": warnings,
                    "missing": profile.missing(), "current_details": profile.model_dump(exclude_none=True),
                    # Explicit instruction: the reply must request every one of these (rejected ones included).
                    "ask_user_for": missing_labels(profile),
                }
                # Field names only: values are PII and stay out of the logs.
                log_event(logger, "tool_update_user_info", round=round_no, accepted=sorted(accepted),
                          rejected=sorted(errors), warnings=sorted(warnings), missing=profile.missing())
            elif call.function.name == "confirm_user_info":
                if not args.get("confirmed"):
                    result = {"confirmed": False, "reason": "user did not confirm"}
                elif profile.missing():
                    result = {"confirmed": False, "reason": f"details still missing: {profile.missing()}"}
                elif not complete_at_start or changed_this_turn:
                    result = {"confirmed": False,
                              "reason": "details changed or were just completed; show the full summary and "
                                        "ask the user to confirm it first"}
                else:
                    confirmed = True
                    result = {"confirmed": True}
                log_event(logger, "tool_confirm_user_info", round=round_no, accepted=result["confirmed"],
                          reason=result.get("reason"))
            else:
                result = {"error": f"unknown tool {call.function.name}"}
            content = json.dumps(result, ensure_ascii=False)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})

    log_event(logger, "collection_tool_rounds_exhausted", level=logging.WARNING)
    return CollectionResult(profile, confirmed, FALLBACK_REPLY[language])
