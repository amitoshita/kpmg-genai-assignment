"""Stateless chatbot microservice (FastAPI).

    uv run uvicorn part2.backend.main:app --port 8000 [--workers 4]

The server keeps no per-user state: each POST /v1/chat carries the client-held phase, profile
and history, and the response returns the updated state. The only shared, read-only state is
the knowledge-base index (built once at startup), so any worker can serve any request and the
service scales horizontally.
"""

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal

import openai
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from openai import AsyncAzureOpenAI
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from part2.backend.kb.index import KnowledgeIndex
from part2.backend.kb.parser import load_knowledge_base
from part2.backend.llm import LLM, UsageMeter
from part2.backend.models import ChatRequest, ChatResponse, ErrorResponse, Health, Usage, UserProfile
from part2.backend.phases.collection import run_collection, sanitize_profile
from part2.backend.phases.qa import run_qa
from shared.azure_clients import Deployments, make_openai_client
from shared.config import REPO_ROOT, Settings, get_settings
from shared.logging import log_event, request_id_var, setup_logging
from shared.metrics import HTTP_LATENCY, HTTP_REQUESTS, REGISTRY, RuntimeStats
from shared.text import contains_hebrew

logger = logging.getLogger(__name__)
VERSION = "1.0.0"
Language = Literal["he", "en"]
KB_DIR = REPO_ROOT / "phase2_data"
STATS = RuntimeStats()  # per process, like the Prometheus metrics (see shared/metrics.py)


@dataclass
class AppState:
    settings: Settings
    llm: LLM
    embedding_deployment: str
    index: KnowledgeIndex | None = None
    index_lock: asyncio.Lock | None = None

    async def ensure_index(self) -> KnowledgeIndex:
        """Build the index if startup could not (e.g. Azure was briefly unavailable)."""
        if self.index is not None:
            return self.index
        assert self.index_lock is not None
        async with self.index_lock:
            if self.index is None:
                self.index = await KnowledgeIndex.build(
                    load_knowledge_base(KB_DIR), self.llm.client, self.embedding_deployment,
                    cache_dir=REPO_ROOT / ".cache" / "embeddings", max_retries=self.settings.max_retries,
                )
        return self.index


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str, message_he: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.message_he = status, code, message, message_he


def build_state(settings: Settings, client: AsyncAzureOpenAI) -> AppState:
    deployments = Deployments.from_settings(settings)
    chat_deployment = deployments.gpt4o if settings.chat_model == "gpt-4o" else deployments.gpt4o_mini
    llm = LLM(client, chat_deployment, settings.max_retries, asyncio.Semaphore(settings.max_concurrent_llm_calls))
    return AppState(settings, llm, deployments.embedding, index_lock=asyncio.Lock())


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_dir, filename="part2.jsonl")
    if not hasattr(app.state, "core"):  # tests inject their own state
        client = make_openai_client(settings)
        app.state.core = build_state(settings, client)
        try:
            await app.state.core.ensure_index()
        except Exception as exc:  # keep serving; /health reports degraded and Q&A retries the build
            log_event(logger, "kb_index_failed", level=logging.ERROR, error_type=type(exc).__name__)
    log_event(logger, "service_start", version=VERSION, chat_deployment=app.state.core.llm.deployment)
    yield
    await app.state.core.llm.client.close()


app = FastAPI(
    title="HMO Services Chatbot",
    version=VERSION,
    description="Stateless chatbot for Maccabi / Meuhedet / Clalit services. All session state "
                "(phase, user profile, history) is held by the client and sent with every request.",
    lifespan=lifespan,
)


def get_state(request: Request) -> AppState:
    return request.app.state.core


State = Annotated[AppState, Depends(get_state)]


# --- middleware & errors -----------------------------------------------------------------


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = (request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12])[:64]
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - started
        route = request.scope.get("route")
        endpoint = getattr(route, "path", "other")  # route template, not the raw path (low cardinality)
        phase = getattr(request.state, "phase", "-")
        HTTP_REQUESTS.labels(endpoint, phase, str(status)).inc()
        HTTP_LATENCY.labels(endpoint).observe(elapsed)
        if endpoint not in ("/metrics", "/v1/stats", "/health"):  # user-facing traffic only
            STATS.record(status, elapsed * 1000)
        log_event(logger, "http_request", method=request.method, path=request.url.path, status=status,
                  latency_ms=round(elapsed * 1000))
        request_id_var.reset(token)


def _error(status: int, code: str, message: str, message_he: str, details: list | None = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "message_he": message_he,
                      "request_id": request_id_var.get(), "details": details}}
    return JSONResponse(status_code=status, content=body)


@app.exception_handler(RequestValidationError)
async def on_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    details = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
    log_event(logger, "request_invalid", level=logging.WARNING, errors=[d["loc"] for d in details])
    return _error(422, "invalid_request", "The request is invalid.", "הבקשה אינה תקינה.", details)


@app.exception_handler(ServiceError)
async def on_service_error(_: Request, exc: ServiceError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message, exc.message_he)


@app.exception_handler(Exception)
async def on_unexpected(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_error", extra={"fields": {"error_type": type(exc).__name__}})
    return _error(500, "internal_error", "Something went wrong. Please try again.", "משהו השתבש. נסו שוב.")


# --- endpoints ---------------------------------------------------------------------------


@app.get("/health", response_model=Health, tags=["ops"])
async def health(state: State) -> Health:
    ready = state.index is not None
    return Health(status="ok" if ready else "degraded", kb_ready=ready,
                  kb=state.index.stats if ready else None, version=VERSION)


@app.get("/metrics", tags=["ops"], response_class=Response,
         responses={200: {"content": {"text/plain": {}}, "description": "Prometheus text format"}})
async def metrics() -> Response:
    """Prometheus metrics for this process: requests, latency, LLM calls/latency/tokens, Azure retries,
    rejected fields, Q&A outcomes."""
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.get("/v1/stats", tags=["ops"])
async def stats() -> dict:
    """Human-readable summary since this process started (latency percentiles over the last 10,000
    user-facing requests)."""
    return STATS.snapshot()


@app.post(
    "/v1/chat", response_model=ChatResponse, tags=["chat"],
    responses={422: {"model": ErrorResponse}, 503: {"model": ErrorResponse}, 504: {"model": ErrorResponse}},
)
async def chat(req: ChatRequest, state: State, request: Request) -> ChatResponse:
    request.state.phase = req.phase  # read by the metrics middleware (shares request.state)
    started = time.perf_counter()
    language: Language = "he" if contains_hebrew(req.message) else "en"
    meter = UsageMeter()
    log_event(logger, "chat_turn_start", phase=req.phase, history_len=len(req.history), language=language)
    try:
        async with asyncio.timeout(state.settings.chat_request_timeout_s):
            if req.phase == "collection":
                response = await _collection_turn(req, state, language, meter)
            else:
                response = await _qa_turn(req, state, language, meter)
    except TimeoutError as exc:
        raise ServiceError(504, "timeout", "The request took too long. Please try again.",
                           "הבקשה ארכה זמן רב מדי. נסו שוב.") from exc
    except openai.APIError as exc:  # includes timeouts and connection errors, after retries
        log_event(logger, "azure_unavailable", level=logging.ERROR, error_type=type(exc).__name__)
        raise ServiceError(503, "llm_unavailable", "The AI service is temporarily unavailable. Please try again.",
                           "שירות הבינה המלאכותית אינו זמין כרגע. נסו שוב בעוד רגע.") from exc

    response.usage = Usage(prompt_tokens=meter.prompt_tokens, completion_tokens=meter.completion_tokens,
                           llm_calls=meter.llm_calls)
    response.latency_ms = round((time.perf_counter() - started) * 1000)
    log_event(logger, "chat_turn_done", phase=req.phase, status=response.status, next_phase=response.phase,
              latency_ms=response.latency_ms, prompt_tokens=meter.prompt_tokens,
              completion_tokens=meter.completion_tokens, llm_calls=meter.llm_calls, sources=len(response.sources))
    return response


async def _collection_turn(req: ChatRequest, state: AppState, language: Language, meter: UsageMeter) -> ChatResponse:
    result = await run_collection(
        llm=state.llm, profile=req.user_profile, history=req.history, message=req.message, language=language,
        enforce_id_checksum=state.settings.enforce_id_checksum, meter=meter,
    )
    missing = result.profile.missing()
    status = "confirmed" if result.confirmed else ("awaiting_confirmation" if not missing else "collecting")
    return ChatResponse(
        phase="qa" if result.confirmed else "collection", status=status, confirmed=result.confirmed,
        reply=result.reply, user_profile=result.profile, missing_fields=missing, language=language,
        request_id=request_id_var.get(),
    )


async def _qa_turn(req: ChatRequest, state: AppState, language: Language, meter: UsageMeter) -> ChatResponse:
    # The profile is client-held state: never trust it. Re-validate before using it for retrieval.
    profile: UserProfile = sanitize_profile(req.user_profile, enforce_id_checksum=state.settings.enforce_id_checksum)
    if profile.missing() or not req.confirmed:
        raise ServiceError(422, "profile_incomplete",
                           f"Q&A needs a complete, confirmed profile. Missing or invalid: {profile.missing()}",
                           "כדי לשאול שאלות יש להשלים ולאשר את הפרטים האישיים.")
    try:
        index = await state.ensure_index()
    except Exception as exc:
        log_event(logger, "kb_unavailable", level=logging.ERROR, error_type=type(exc).__name__)
        raise ServiceError(503, "kb_unavailable", "The knowledge base is not available right now.",
                           "מאגר המידע אינו זמין כרגע.") from exc
    result = await run_qa(llm=state.llm, index=index, embedding_deployment=state.embedding_deployment,
                          profile=profile, history=req.history, message=req.message, meter=meter,
                          enforce_id_checksum=state.settings.enforce_id_checksum)
    if result.profile_changed:
        # Back to confirmation: the next turn is a collection turn, and Q&A resumes once the user confirms.
        return ChatResponse(
            phase="collection", status="awaiting_confirmation", confirmed=False, reply=result.reply,
            user_profile=result.profile, missing_fields=result.profile.missing(), language=language,
            request_id=request_id_var.get(),
        )
    return ChatResponse(
        phase="qa", status="answered", confirmed=True, reply=result.reply, user_profile=profile,
        language=language, sources=result.sources, contacts=result.contacts, request_id=request_id_var.get(),
    )
