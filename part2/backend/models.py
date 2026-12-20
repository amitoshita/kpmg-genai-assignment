"""API contract. The server keeps no session: every request carries the whole client-held state
(phase, profile, history) and every response returns the updated state for the client to store."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from part2.backend.validators import PROFILE_FIELDS

Phase = Literal["collection", "qa"]
Status = Literal["collecting", "awaiting_confirmation", "confirmed", "answered"]

MAX_HISTORY_MESSAGES = 60  # request limit (abuse guard); clients send a recent window, not the full log
MAX_MESSAGE_CHARS = 2000
# Only the most recent messages go into the LLM prompt. Safe because the real session state (the
# validated profile and the phase) travels separately and is injected into the system prompt.
LLM_CONTEXT_MESSAGES = 24


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class UserProfile(BaseModel):
    """Partial during collection; complete (and re-validated by the server) for Q&A."""

    model_config = ConfigDict(extra="forbid")

    first_name: str | None = None
    last_name: str | None = None
    id_number: str | None = None
    gender: str | None = None
    age: int | None = None
    hmo: str | None = None
    hmo_card_number: str | None = None
    tier: str | None = None

    def missing(self) -> list[str]:
        return [f for f in PROFILE_FIELDS if getattr(self, f) is None]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Phase
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    user_profile: UserProfile = Field(default_factory=UserProfile)
    history: list[ChatMessage] = Field(default_factory=list, max_length=MAX_HISTORY_MESSAGES)
    confirmed: bool = Field(default=False, description="Client-held flag: the user confirmed their details")


class Source(BaseModel):
    category: str
    service: str
    hmo: str
    tier: str
    benefit: str
    score: float


class Contact(BaseModel):
    category: str
    hmo: str
    phones: str
    extension: str
    url: str


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0


class ChatResponse(BaseModel):
    phase: Phase
    status: Status
    confirmed: bool
    reply: str
    user_profile: UserProfile
    missing_fields: list[str] = Field(default_factory=list)
    language: Literal["he", "en"]
    sources: list[Source] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    latency_ms: int = 0
    request_id: str


class ErrorBody(BaseModel):
    code: str
    message: str
    message_he: str
    request_id: str
    details: list[dict] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    kb_ready: bool
    kb: dict | None = None
    version: str
