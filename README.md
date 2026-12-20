# KPMG GenAI Assessment

Two production-minded GenAI services, built only on the native Azure SDKs: `openai` (`AsyncAzureOpenAI`) and `azure-ai-documentintelligence`. No LangChain or LlamaIndex is used.

1. **Part 1: Form 283 field extraction.** Azure Document Intelligence layout OCR, then GPT-4o strict structured outputs, then deterministic post-processing. The result is JSON in the exact assignment schema, with a validation report shown next to it and an eval harness with reviewed ground truth.
2. **Part 2: HMO services chatbot.** A stateless FastAPI microservice. User details are collected entirely by the LLM through function calling and checked by the server. Q&A is grounded in the HTML knowledge base for the user's own HMO and tier. A Gradio frontend holds all session state.

| Part 1: extraction + validation report | Part 2: Hebrew chat (RTL) | Part 2: English, phone width |
|---|---|---|
| ![Part 1](docs/img/part1_he_desktop.png) | ![Part 2 Hebrew](docs/img/part2_he_desktop.png) | ![Part 2 English narrow](docs/img/part2_en_narrow.png) |

The original assignment is in [`ASSIGNMENT.md`](ASSIGNMENT.md).

## Highlights
- **Part 1 accuracy:** GPT-4o scores **100%** on author-reviewed ground truth (3 Hebrew forms × 3 runs), on a 150-DPI JPG and a 2°-rotated scan of the same form, and on an **English-filled form** ([details](#evaluation-make-eval)).
- **Validation without ground truth:** the validation layer flagged **every** GPT-4o-mini extraction error (35/35) on its own, including swapped header dates, and data issues (impossible date order, 10-digit IDs) are reported, never silently "fixed".
- **Deterministic checkboxes:** gender, accident location and health fund come from checkbox geometry, de-skewed and with ambiguity detection. When the evidence is incomplete, the code falls back to the LLM instead of guessing.
- **Stateless chatbot API:** the session lives in the client and is re-validated on every request. User details are collected entirely by the LLM through function calling, with server-side validation and a confirmation gate. Profile changes during Q&A go back to confirmation.
- **Retrieval chosen by measurement:** on Hebrew, ada-002 can't tell covered from uncovered questions (off-topic queries outscore real matches; [probe](docs/retrieval_probe.md)). So the LLM routes each question to exact catalog entries through a tool, followed by a hard HMO/tier filter and then semantic ranking.
- **Q&A eval: 100% of answered turns pass** every check (routing, isolation, figures, extensions, off-KB refusals, profile changes) across 19 hard cases × 3 runs. The single failure was a rate-limit 503 from the shared deployment ([details](#evaluation-make-eval-qa)).
- **Engineering:** Docker Compose for all three services, 270 offline tests, structured JSON logs with request IDs and PII masking, Prometheus `/metrics` and a `/v1/stats` summary, versioned prompts with a changelog of fixes.

---

## Contents
- [Highlights](#highlights)
- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Part 1: Form 283 extraction](#part-1-form-283-extraction)
- [Part 2: HMO chatbot](#part-2-hmo-chatbot)
- [Engineering: config, resilience, logging, tests](#engineering)
  - [Monitoring](#monitoring)
- [Assumptions](#assumptions)
- [Limitations and future work](#limitations-and-future-work)

---

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/) and the Azure credentials. Python 3.12 is pinned and installed by uv.

```bash
make install             # uv sync (Python 3.12 + locked dependencies)
cp .env.example .env     # fill in endpoint, keys, API version and deployment names (never committed)
make smoke               # pings gpt-4o, gpt-4o-mini, ada-002 and Document Intelligence
make test                # 270 tests, all Azure calls mocked
```

| Command | What it does | URL |
|---|---|---|
| `make part1` | Part 1 UI: upload a PDF/JPG/PNG and get JSON plus a validation report | http://localhost:7860 |
| `make backend` | Part 2 API (FastAPI), with OpenAPI docs at `/docs` and status at `/health` | http://localhost:8000 |
| `make frontend` | Part 2 chat UI. Needs `make backend` running | http://localhost:7861 |
| `make extract` | Part 1 CLI on the three sample forms, writing to `.cache/runs/` (`MODEL=gpt-4o-mini` to switch) | |
| `make eval` | Part 1 eval: both models × 3 runs × 5 inputs | |
| `make eval-qa` | Part 2 eval: 19 Q&A cases × 3 runs through the real API | |
| `make demo` | Scripted Hebrew and English conversations against the running backend, with automatic checks | |
| `docker compose up --build` | All three services in containers (see below) | :8000 / :7861 / :7860 |

### Without uv (pip)
```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # runtime dependencies, pinned from uv.lock
cp .env.example .env                     # fill in the Azure settings
python -m scripts.smoke                  # connectivity check
python -m part1.app                      # Part 1 UI  (:7860)
uvicorn part2.backend.main:app --port 8000   # Part 2 API (:8000)
python -m part2.frontend.app             # Part 2 UI  (:7861)
pip install pytest pytest-asyncio && python -m pytest -q   # tests
```
`requirements.txt` is generated with `make requirements` (`uv export`, runtime only). Python 3.12 is required.

### With Docker
```bash
cp .env.example .env     # fill in the Azure settings first
docker compose up --build
```
This starts three services from one image: `backend` on :8000, `frontend` on :7861 and `part1` on :7860. The frontend reaches the backend by its service name (`BACKEND_URL=http://backend:8000`) and starts only once the backend's healthcheck reports the knowledge base loaded. Azure settings are injected at runtime from `.env` (`env_file`) and are never copied into the image; `.dockerignore` excludes `.env`, the venv, caches and logs. The image installs runtime dependencies only, from `uv.lock`, and runs as a non-root user. Named volumes keep the embedding cache, the OCR cache and the logs across restarts.

<sub>Homebrew/colima users (not needed with Docker Desktop): add `"cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"]` to `~/.docker/config.json` so `docker compose` finds the plugin.</sub>

If a port is already taken, override the host side, e.g. `BACKEND_HOST_PORT=18000 FRONTEND_HOST_PORT=17861 PART1_HOST_PORT=17860 docker compose up --build`. This was verified end to end with `docker compose up --build` (Docker 29, Compose 5.8, colima on macOS arm64), building from a clean state with no cached image:
- the image builds
- all three services start, and the backend's healthcheck passes once the KB is loaded
- both UIs return 200, and the frontend container reaches the backend by service name
- a chat sent through the frontend UI and a form extraction through the `part1` container both work against Azure
- the image contains no `.env` and runs as a non-root user

Settings (see `.env.example`): `CHAT_MODEL` (gpt-4o), `MAX_RETRIES` (4), `REQUEST_TIMEOUT_S`, `CHAT_REQUEST_TIMEOUT_S`, `MAX_CONCURRENT_LLM_CALLS` (per worker), `ENFORCE_ID_CHECKSUM` (false) and `BACKEND_URL`, plus `SERVER_HOST`, `FRONTEND_PORT` and `PART1_PORT` for the UIs. Read Hebrew output in the UI or in files; terminals often display RTL text reversed.

### Repository layout
```
shared/          settings, Azure client factories, retry/backoff, JSON logging + PII masking,
                 versioned prompt loader, Hebrew text utils, Israeli ID/phone rules, UI theme
part1/           ocr.py → layout.py → extractor.py → postprocess.py → validation.py, pipeline.py, app.py, cli.py
  prompts/       extract_283_system.v{1,2}.md, extract_283_user.v1.md, CHANGELOG.md
  eval/          run_eval.py, variants.py (JPG / rotated), ground_truth/ (+ page images), results/
part2/backend/   main.py (FastAPI), models.py, validators.py, llm.py, kb/{parser,index}.py,
                 phases/{collection,qa}.py, prompts/{collection,qa}.vN.md + CHANGELOG.md
part2/frontend/  app.py (Gradio, client-held state), assets/
part2/eval/      qa_cases.json, run_qa_eval.py, results/
docs/            retrieval_probe.md (ada-002 measurements), img/ (screenshots)
scripts/         smoke.py, chat_client.py (make demo)
tests/           pytest suites per module, fixtures with real Document Intelligence output
```

---

## Architecture

### Part 1: extraction pipeline (`part1/pipeline.py`)
```mermaid
%%{init: {"flowchart": {"diagramPadding": 30}}}%%
flowchart LR
  UI1["Gradio UI / CLI"] --> OCR["OCR<br/>Document Intelligence<br/>prebuilt-layout"]
  OCR --> LAY["Layout view<br/>visual rows +<br/>checkbox pairing"]
  LAY --> GPT["GPT-4o<br/>strict json_schema"]
  GPT --> PP["Post-processing<br/>checkbox geometry, printed 0,<br/>ID as written"]
  PP --> VAL["Validation report"]
  LAY -. "checkbox pairs" .-> PP
  OCR -. "word confidence, digits on page,<br/>label positions" .-> VAL
  VAL ~~~ PAD1["spacer for the viewer controls"]
  style PAD1 fill:none,stroke:none,color:transparent
```

### Part 2: chatbot service (`part2/backend`)
```mermaid
%%{init: {"flowchart": {"diagramPadding": 30}}}%%
flowchart LR
  FE["Gradio frontend<br/>all session state in gr.State"] -->|"POST /v1/chat<br/>phase, profile, history, message"| API["FastAPI /v1/chat<br/>stateless, re-validates<br/>the client profile"]
  API <-->|"prompt + tools / tool calls"| LLM["GPT-4o"]
  API -->|"collection: update_user_info, confirm_user_info<br/>Q&A: request_profile_change"| VALID["Server-side validators<br/>the authority: accept / reject"]
  API -->|"Q&A: search_services"| RET["Retriever<br/>filter HMO + tier, then services,<br/>then cosine rank"]
  RET -->|"embed the query"| ADAQ["ada-002"]
  RET --> IDX["KB index, read-only<br/>324 records + 6 overviews"]
  subgraph BUILD["Built once at startup, cached on disk"]
    HTML["phase2_data/*.html"] --> PARSER["Parser<br/>324 records + contacts"]
    PARSER --> EMB["ada-002 embeddings"]
  end
  EMB --> IDX
  VALID -. "accepted values become the updated profile + status,<br/>returned with the reply and sources" .-> FE
```

### Part 2 session flow (`phases/collection.py`, `phases/qa.py`)
The states are the API's `status` values. `collecting` and `awaiting_confirmation` run with `phase=collection`, and `confirmed` and `answered` with `phase=qa`.
```mermaid
stateDiagram-v2
  [*] --> collecting: client greeting (no backend call)
  collecting --> collecting: update_user_info, rejected values fed back, model asks for what is missing
  collecting --> awaiting_confirmation: all 8 fields valid, model shows the summary
  awaiting_confirmation --> awaiting_confirmation: valid correction, updated summary
  awaiting_confirmation --> collecting: a field becomes missing or invalid (server re-validation)
  awaiting_confirmation --> confirmed: confirm_user_info, accepted only if the summary was shown and nothing changed this turn
  confirmed --> answered: Q&A turn (search_services, or a rejected change)
  answered --> answered: next question, or a rejected request_profile_change (nothing changes)
  confirmed --> awaiting_confirmation: request_profile_change applied
  answered --> awaiting_confirmation: request_profile_change applied (e.g. a new tier)
  note left of collecting: Start over (client-side) resets any state to here
```

### One Q&A turn (`phases/qa.py`)
The first LLM call uses `tool_choice=required`, so the model must either search or change a detail.
```mermaid
%%{init: {"sequence": {"diagramMarginX": 300, "diagramMarginY": 40}}}%%
sequenceDiagram
  participant B as Browser
  participant F as FastAPI /v1/chat
  participant L as GPT-4o
  participant K as KB + ada-002
  B->>F: phase=qa, profile, history, message (+ X-Request-ID)
  F->>F: re-validate the client-held profile (untrusted)
  F->>L: system qa.v4 (HMO, tier, catalog) + history, tool_choice=required
  alt question about services
    L-->>F: search_services(services, categories, Hebrew keywords, compare_tiers)
    F->>K: embed query, filter HMO + tier, then services, then cosine rank
    K-->>F: records (verbatim) + contacts
    F->>L: tool result (tool_choice=auto, at most one more search)
    L-->>F: answer grounded in the records
    Note over F,K: Off-KB question = no catalog match. Neighbours go to the model only, no sources are returned, and the model says it is not covered.
    F->>F: sanitize links (KB URLs only)
    F-->>B: status=answered, reply, sources, contacts
  else user changes a detail
    L-->>F: request_profile_change(changed fields)
    F->>F: server-side validators (the authority)
    F->>L: applied or rejected + instruction (tool_choice=none)
    L-->>F: updated summary and a request to confirm, or the reason for rejection
    F-->>B: applied = phase=collection, awaiting_confirmation, no sources. Rejected = answered, profile unchanged
  end
```

---

## Part 1: Form 283 extraction

### How it works
1. **OCR:** `prebuilt-layout` with markdown output, page 1 only, since page 2 is printed instructions. I keep words with confidence, lines, selection marks and page geometry. The PDF's own text layer is never used, because it stores Hebrew in visual (reversed) order.
2. **Layout view (`layout.py`):** DI's reading order separates labels from their values on this form. For example, "תאריך לידה" lands next to the ID digits. So the prompt also gets every line grouped into visual rows, ordered right to left, with x-ranges as a percentage of page width. That lets the model align values under labels. This is how the side-by-side header dates are told apart: by position, not by order.
3. **Extraction:** GPT-4o with a **strict `json_schema`** response format generated from the Pydantic model, at temperature 0. The output always has exactly the README keys, every field present, and `""` for missing values. The prompt (`extract_283_system.v2.md`) maps each English key to its Hebrew label and covers the box-digit dates (DDMMYYYY), the phone rule, the checkbox rule, and copying values verbatim without translating or "fixing" them.
4. **Deterministic post-processing (`postprocess.py`):** every change is recorded as a note shown in the UI.
   - **Checkbox fields** (gender, accident location, health fund) come from **geometry**, not the LLM. On this form each box sits to the right of its label. The page is de-skewed using DI's angle, each box is paired with the nearest label that overlaps it vertically, and a pairing is marked ambiguous when no label is close enough, two labels are about equally close, or DI isn't sure the box is ticked. The code overrides the model only if **every option of the group is found once with a reliable label**; otherwise the model's value stands. Why: GPT-4o misread ex3's health fund in both prompt versions, while the geometry was right on every sample, including a rotated scan.
   - **Phones:** the first box of each phone number holds a **printed "0"** that OCR reads as 6 or 8 (4 of the 6 sample phone fields). The printed digit is restored only when the result is a plausible Israeli number; handwritten digits are never changed.
   - **ID:** separators are removed and the digits are kept **exactly as written**, never truncated. See [Assumptions](#assumptions).
5. **Validation (`validation.py`)** checks the form without ground truth. Levels are error (impossible as stored), warning (needs review) and info (an automatic correction):
   - **schema:** exact key set and types
   - **formats:** ID length and check digit, mobile `05X`, landline patterns, 7-digit postal code, real calendar dates, `HH:MM`
   - **cross-field:** injury ≤ filling ≤ receipt, birth before injury, plausible age, future dates, and boxed injury date = the date written in section 3
   - **completeness:** overall, key fields, claimant sections, medical section
   - **OCR confidence:** per extracted value
   - **digits not on the page:** a date, ID or phone whose digits don't appear in the OCR text at all, which catches reordered dates
   - **signature:** a value equal to the printed "חתימה" label or the applicant's name
   - **checkbox disagreement:** pairing and model disagree; both values are shown
   - **form type:** the OCR text must contain at least 2 of the 3 printed markers of form 283 ("בל/283", the title "בקשה למתן טיפול רפואי", "לנפגע עבודה"). Otherwise the report status becomes **"not form 283"**, with a banner in the UI.
   - **header dates under the wrong label:** the two side-by-side header dates are checked against the label each one physically sits under, which catches a swapped pair

   Sample data is never "fixed". ex1's clinic receipt date (1999) before its injury date (2022) is kept as written and reported as a warning.

### Evaluation (`make eval`)
The full pipeline runs 3 times per input per model, and every one of the 35 leaf fields is compared with ground truth. Results: [`part1/eval/results/latest.md`](part1/eval/results/latest.md).

**Sample size.** The inputs are:
- **3 filled sample forms** (Hebrew)
- **2 robustness variants** of ex1: page 1 as a 150-DPI JPG, and a 200-DPI JPG rotated 2°
- **1 English-filled form**, generated from the blank template by [`make_english_form.py`](part1/eval/make_english_form.py). Its English values are typed into the fields, and it ticks options the Hebrew samples don't use (female, road accident at work, Maccabi).

That is 6 inputs and 210 field comparisons per run, all one template, all typed, not handwritten. 100% here means "no errors observed", not "error rate below some bound". All labels, including the English form's, were reviewed and signed off by the author. The headline accuracy row uses the 3 Hebrew forms, and the English form has its own row.

**Ground truth.** The labels were drafted from model output, then corrected and signed off by me (the author) against rendered page images in `ground_truth/img/`, not the PDF text layer. `manifest.json` records the review. A document with unreviewed labels is skipped, or included with `--allow-draft` and marked DRAFT, so a draft never mixes into the results silently. Labels follow the same "as written" rules as extraction.

**Scoring.**
- **Strict:** equal after Hebrew normalisation (NFC, ״→", ׳→', niqqud and bidi marks removed, whitespace collapsed), and digit by digit for numeric fields.
- **Lenient:** additionally allows a fuzzy ratio of at least 90 for the four long free-text fields. This forgives punctuation and spacing, not different words.

Errors are classified as missed, hallucinated or wrong. In these runs strict and lenient are identical, so no result depends on leniency.

| Metric (3 runs × 6 inputs) | gpt-4o | gpt-4o-mini |
|---|---|---|
| Accuracy, 3 Hebrew forms (strict = lenient) | **100%** | 94.0% |
| Accuracy, JPG 150 DPI / rotated JPG | 100% / 100% | 91.4% / 93.3% |
| Accuracy, English-filled form | **100%** | 100% |
| Identical output across the 3 runs | 100% | 89.5% |
| LLM latency p50 | ~2.4 s | ~2.6 s |
| OCR latency (uncached, page 1) | ~4.5–7 s | |
| Est. cost per form (list prices) | ~$0.016 | ~$0.001 |
| Model errors also flagged by validation (no ground truth needed) | none to flag | 35 / 35 |

**Model choice: GPT-4o.** Mini keeps making the same mistakes: it puts the printed label or the applicant's name into `signature`, and it reorders birth-date digits (02/02 → 20/02). It is also less stable. In one run it swapped ex2's two header dates, and its accuracy on the Hebrew forms was 97.1% in the Dec 19 run but 94.0% in this one, against a steady 100% for GPT-4o. It isn't faster here either. At about 1.6¢ per form, accuracy wins. A cost-sensitive alternative is to run mini first and escalate to GPT-4o whenever validation warns; on this sample, validation flagged every mini error.

**What a production eval would add:**
- more forms, with per-field confidence intervals
- more **English-filled** and mixed-language forms, including handwritten English (one typed English form is measured)
- **real scans and phone photos** (noise, perspective, folds, larger rotations)
- **handwriting variety**
- checkbox edge cases ("אחר" with text, several boxes ticked) and filled medical sections
- validation *precision*, meaning false alarms on correct values
- the eval run in CI on every prompt or model change (results already record the prompt version)

---

## Part 2: HMO chatbot

### API contract (stateless)
`POST /v1/chat`. The client sends its full state, and the server returns the next state. Both sides are Pydantic models, documented at `/docs`.
```json
{"phase": "qa", "confirmed": true, "message": "כמה הנחה על סתימות?",
 "user_profile": {"first_name": "דנה", "last_name": "כהן", "id_number": "000000018", "gender": "נקבה",
                  "age": 34, "hmo": "כללית", "hmo_card_number": "987654321", "tier": "כסף"},
 "history": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}]}
```
The response contains `phase`, `status` (`collecting | awaiting_confirmation | confirmed | answered`), `confirmed`, `reply`, the updated `user_profile`, `missing_fields`, `language`, `sources` (the KB records used, verbatim), `contacts`, `usage` (tokens and LLM calls), `latency_ms` and `request_id`.

**Conversation length.** The request accepts up to 60 history messages, which guards against abuse. The frontend sends only the most recent 40, so even long conversations never hit the limit, while the full conversation stays in the browser for display. The server puts only the last 24 messages into the LLM prompt, which keeps cost and latency bounded. That is safe because the real session state, the validated profile and the phase, travels separately and is injected into the system prompt on every turn.

Errors are typed and bilingual: `{"error": {"code", "message", "message_he", "request_id"}}`. The codes are 422 (invalid request, or an incomplete or unconfirmed profile for Q&A), 503 (Azure unavailable after retries), 504 (time budget exceeded) and 500 (internal error, no details leaked). `GET /health` reports whether the KB index is loaded, with its counts. `GET /metrics` (Prometheus) and `GET /v1/stats` (JSON summary) are described under [Monitoring](#monitoring).

**Why it scales.** The server holds no per-user state. The only shared state is the read-only KB index, built once at startup and cached on disk, so any worker can serve any request (`uvicorn --workers N`, or replicas behind a load balancer, no sticky sessions). Endpoints are async on one shared `AsyncAzureOpenAI` connection pool, with a per-worker semaphore capping concurrent Azure calls. In testing, 9 parallel Q&A requests with different HMO and tier combinations finished in 3.9 s total, about one request's latency, each with its own correct answer. The Q&A eval runs its cases concurrently through the same API.

### Phase 1: collection, driven only by the LLM
There is no scripted question flow and no form. The model converses and calls tools; the server is the authority on what is accepted.
- **`update_user_info`** (strict schema; every field nullable; values passed exactly as the user said them). The server validates each value:
  - names: letters only
  - ID: **exactly 9 digits**; the check digit is a soft warning unless `ENFORCE_ID_CHECKSUM=true`, so a reviewer can test with `123456789`
  - card number: 9 digits
  - age: 0–120
  - HMO, tier and gender: normalised from Hebrew or English to canonical values

  The server returns `accepted`, `rejected` (with reasons), `missing` and an explicit `ask_user_for` list. The model then explains rejections and asks for everything still missing, in the user's language.
- **Confirmation gate:** `confirm_user_info` succeeds only if the profile was **already complete when the turn started**, meaning the user has seen the summary, and **nothing changed during the turn**. Corrections lead to a new summary.
- **Changing details later:** in Q&A, `request_profile_change` validates and applies the change, then sends the session back to `awaiting_confirmation`. Nothing is searched or quoted with unconfirmed details. The prompt has a hard rule never to claim an update unless the tool applied it. This fixed a bug found in manual testing, where "my tier is actually ארד" was silently ignored.
- The collection phase never states service information (`collection.v4`). Answers come only from Q&A retrieval.

### Phase 2: Q&A over the knowledge base
- **Parsing (`kb/parser.py`):** BeautifulSoup reads the document structure, not file names, which contain typos ("dentel", "pragrency"). It produces **324 records** (6 categories × 6 services × 3 HMOs × 3 tiers) with the text kept verbatim, including values that look inconsistent (e.g. Clalit Bronze dental cosmetics 20% > Silver 15%), plus per-category, per-HMO contacts with their **phone extensions** (1–18) and URLs. The stray "Citations" text is ignored.
- **Retrieval, routed by the model through a tool:** the model must call `search_services` with exact catalog names (strict enums for the 6 categories and 36 services) and a short Hebrew keyword query. The server then:
  1. hard-filters to the user's **HMO and tier**, or all tiers of the same HMO when `compare_tiers` is set
  2. filters to the named services or categories
  3. ranks by ada-002 cosine similarity

  The answer prompt (`qa.v4`):
  - grounds every statement in the returned records and cites category and service
  - ends with the phone line, the **extension** and the URL
  - says explicitly when the KB doesn't cover a question

  As a hard guarantee, links are rewritten server-side: KB URLs are shown verbatim and any other URL is removed. This was added after a reply titled a correct URL "Rambam … page".
- **Why routing rather than a similarity threshold (measured, [`docs/retrieval_probe.md`](docs/retrieval_probe.md)):**
  - On this Hebrew KB, ada-002 similarities are compressed into **0.80–0.92**.
  - An off-topic query ("knee replacement", 0.854) scores **higher** than the correct match for "fillings" (0.818), so no threshold can separate covered from uncovered questions.
  - Full questions retrieve worse than keywords, and English queries worse still.
  - The catalog is tiny, so the model routes reliably: it also turns English questions and follow-ups ("and for root canals?") into catalog entries plus Hebrew keywords.
- **Why this fits a small KB, and how it scales:** 330 chunks fit in one numpy matrix, so exact search takes under a millisecond and needs no vector database. Embeddings are computed once and cached on disk, keyed by a hash of the content and the model, so any HTML change re-embeds automatically. For a larger KB, the interface stays the same:
  - swap the matrix for **Azure AI Search or pgvector with metadata filters** (HMO, tier and category become filter fields)
  - replace the enum catalog with a category-level router plus hybrid BM25 + vector search and a reranker
  - re-embed incrementally per document
  - move to a stronger multilingual embedding model (e.g. text-embedding-3), and re-run the probe before trusting thresholds

### Frontend (Gradio)
- **All session state lives in `gr.State`:** UI language, phase, profile, confirmed flag, the history sent to the backend, and per-turn sources and request IDs. The frontend talks only to the backend; a test asserts it imports no Azure SDK and no secrets config.
- **Hebrew-first RTL.** A עברית / English toggle flips the page direction and every label. Chat bubbles are mirrored like WhatsApp in Hebrew (bot right, user left) and normal in English, and each paragraph takes its own direction, so English answers inside a Hebrew page read correctly.
- **Bidirectional text, handled systematically** (`shared/bidi.py`). Inside Hebrew text, every LTR fragment becomes an isolated island, so it can't reorder or flip: numbers, quoted values, IDs, phones like "2700*" or "03-9766111", field paths and Latin words.
  - **HTML** (reports, cards, sources, chat replies) uses `<bdi>`.
  - **Gradio's own labels** are plain text, so they use the Unicode isolates FSI/PDI. In Hebrew mode the labels are switched to RTL, overriding Gradio's forced LTR, and the accordion arrow moves to the right.
  - **Templates:** validation findings come from Hebrew and English templates (`part1/messages.py`) that isolate each value. A hyphenated prefix stays on the same line as its value ("ל-'0502474947'"), and field paths are shown as LTR chips.
  - **JSON view:** the JSON keeps its LTR structure, and each string value is its own bidi island, so Hebrew values read correctly. Part 1 also has a readable **Fields** tab (Hebrew/English label + value) next to the raw JSON.
- **Details card:** a colored phase pill, ✅/⬜ fields, HMO and tier badges, and a collapsible technical section with the session and request IDs.
- **Sources:** a collapsed "מקורות (N)" / "Sources (N)" section inside each answer, quoting the KB records and the contact line.
- **Messages and errors:** your message appears immediately, and backend errors show in the user's language with the state unchanged, so retrying just works.
- **Privacy and safety:** all user values are HTML-escaped, and Gradio analytics are disabled because the app handles personal data.

### Evaluation (`make eval-qa`)
There are 19 cases (24 turns) × 3 runs, sent through the real API in-process (ASGI transport, real Azure OpenAI), running concurrently and holding state client-side like the frontend. **Expected figures and extensions are derived from the parsed KB**, not typed by hand. Results: [`part2/eval/results/latest.md`](part2/eval/results/latest.md).

The hard cases:
- **synonyms outside the catalog wording:** "ניקוי אבנית" → dental check-ups and cleaning, "לייזר לעיניים" → vision correction, "chiropractic", "quit smoking"
- **two services** in one question
- **follow-up** resolution
- **tier comparison** (Hebrew and English)
- **a question about another HMO**
- **off-KB questions:** physiotherapy, dermatology, flu vaccine, weather
- **profile changes in Q&A:** tier, HMO, and an invalid card number

**Checks per turn:**
- **routing:** the expected services are cited
- **isolation:** only the user's HMO and tier are cited
- **facts:** the reply contains the main figure from the KB record
- **contact:** the right extension is given
- **URLs:** every URL comes from the KB
- **off-KB:** no sources, and the reply says the topic isn't covered
- **phase and profile:** correct after a change

Negative-control unit tests show each check fails on a wrong reply.

| Result | Value |
|---|---|
| Case pass rate (19 cases × 3 runs) | **98.2%** (56/57); 18/19 cases pass in every run |
| Quality checks on answered turns: routing, isolation, facts, contact, URLs, off-KB, phase, profile | **100%** (71/71 answered turns) |
| The one failure | `en-off-kb-vaccine`, run 1: **HTTP 503 after 4 rate-limit retries** on the shared deployment (typed bilingual error returned; not an answer-quality failure) |
| By type: synonym / two-service / follow-up / tier-compare / other-HMO / profile-change / direct / off-KB | 12/12 · 3/3 · 3/3 · 6/6 · 3/3 · 9/9 · 9/9 · 11/12 |
| Latency, single user (from `make demo`) | collection turn ~2–3 s, Q&A turn ~3–4 s (2 LLM calls + 1 embedding) |
| Latency under the eval's concurrent load | p50 9.3 s, p95 25 s, inflated by 138 rate-limit back-offs |

**About the one failure:** it was **not a wrong answer**. `en-off-kb-vaccine` (run 1) received an HTTP 503 because the shared Azure OpenAI deployment kept rate-limiting (429) while the eval ran 3 cases concurrently. The request was retried 4 times with backoff that honoured `Retry-After`, and then the API returned its typed, bilingual "AI service temporarily unavailable" error, as designed. The same case passed in the other two runs, and every turn that received an answer passed every quality check.

The same scenarios also run as `make demo`, with automatic checks:
- every collection reply asks for all missing fields
- no collection reply states a benefit figure
- a greeting-only message gets a short reply with no second introduction
- a profile change in Q&A goes back to confirmation, and answers afterwards use the new tier

The eval uses a small, hand-designed case set. A production eval would add real user questions, an LLM-as-judge for answer faithfulness beyond the key figures, and per-category coverage.

---

## Engineering

- **Configuration:** `pydantic-settings` reads `.env`. Secrets are `SecretStr`, so they never appear in logs or reprs. `.env.example` is committed and `.env` is git-ignored.
- **Dependency injection:** clients are built by factories in `shared/azure_clients.py` and passed in; pipeline and phases never read the environment. Tests inject fakes, such as a scripted fake LLM for the API contract tests.
- **Resilience:**
  - SDK retries are disabled and `shared/retry.py` owns retrying: exponential backoff with full jitter that honours `Retry-After`, only for timeouts, connection errors, 429 and 5xx. Every attempt is logged.
  - Per-call timeouts, a per-request time budget (504), and a per-worker concurrency semaphore.
  - The KB index build is retried lazily if Azure was down at startup, and `/health` reports `degraded` meanwhile.
  - Cache files (embeddings, OCR results) are written atomically (temp file, then rename), so several workers starting together never read a half-written file.
  - In the Q&A eval the retry layer absorbed 138 rate-limit responses; only one request exhausted its budget, and it failed gracefully.
- **Logging and monitoring:** one JSON line per event to the console and to rotating `logs/*.jsonl`, each carrying a `request_id`. With several workers or replicas, collect the console stream (as Docker does) rather than the shared file. The frontend sends `X-Request-ID` (`<session>-<turn>`) and the backend echoes it.
  - **Events:** `http_request`, `chat_turn_start/done` (phase, status, latency, tokens, LLM calls), `llm_call` (operation and prompt version, latency, tokens, finish reason, tool names), `tool_update_user_info` / `tool_confirm_user_info` / `tool_request_profile_change` (**field names only**), `retrieval` (query, routed services, tiers, chunk IDs with scores), `azure_call_retry`, `kb_index_ready`, and the Part 1 `ocr_done` / `extraction_done` / `pipeline_done`.
  - **PII:** runs of 9–10 digits (IDs, card numbers, phones) are masked on the final serialised line, whichever field they are in. Third-party HTTP loggers are silenced.
- **Prompts** are files named `<name>.v<N>.md`, next to the code that uses them. The loader picks the latest version, every LLM call logs the version it used, and each bump has a reason in `prompts/CHANGELOG.md`. The current versions are Part 1 v2, `collection` v5 and `qa` v4. Each bump came from a concrete observed failure.
- **Tests:** `make test` runs **270 tests** with no network access:
  - Part 1: layout and checkbox pairing on real DI fixtures, including synthetic ±6° skew and 150× scale, and a real rotated scan (39); post-processing (32); validation (30); schema compliance against the README and the pipeline with fakes (9); bidi-safe rendering of the validation findings in Hebrew and English (6); out-of-scope documents, i.e. form-type detection, a pipeline run on non-283 documents and the UI banner (13)
  - Part 2: validators (38); parser and index, metadata isolation and the embedding cache (19); API contract with a scripted fake LLM, covering collection, confirmation, profile changes, Q&A, 422/503/500, OpenAPI and the bounded LLM context (26); frontend logic with the backend mocked over HTTP, including the history window and bidi isolation of replies and sources (14); eval-checker negative controls and the link sanitizer (9)
  - shared: retry, logging, prompts, Hebrew text and atomic cache writes (16); bidi helpers and the isolated Gradio labels (12)
  - monitoring: `/metrics` exposition and counters after real chat turns (request, LLM, tokens, rejected fields, Q&A outcome, retries), `/v1/stats` error rate and percentiles, cost estimate and the Part 1 summary line (7)

  `ruff` lint is clean.
- **Git history:** one commit per milestone and per fix, each with its reasoning.

### Monitoring

Logs explain a single request; metrics show how the service behaves over time. Both Part 2 endpoints are on the backend and are excluded from the user-traffic numbers (`shared/metrics.py`).

- **`GET /metrics`** (Prometheus text format, `prometheus_client`):

  | Metric | Labels | Answers |
  |---|---|---|
  | `hmo_http_requests_total` | endpoint (route template), phase, status | traffic, error rate per phase |
  | `hmo_http_request_duration_seconds` (histogram) | endpoint | p50/p95/p99 latency |
  | `llm_calls_total`, `llm_call_duration_seconds` | operation (`collection`, `qa`, `extract`), outcome | LLM load and latency, including retries |
  | `llm_tokens_total` | model (deployment), kind (prompt/completion) | token spend; embeddings count as prompt tokens |
  | `azure_retries_total`, `azure_failures_total` | operation, error type | throttling (429) and outages |
  | `collection_rejected_fields_total` | field | how often users (or the model) give invalid values |
  | `qa_answers_total` | outcome: `routed` (grounded in catalog records), `off_kb`, `profile_change` | coverage gaps in the knowledge base |

- **`GET /v1/stats`** is a JSON summary for a quick human check: uptime, request count, counts by status class, error rate (5xx), p50/p95 latency over the last 10,000 requests, LLM calls, tokens, retries, rejected fields and Q&A outcomes.
- **Part 1** has no server, so it reports per run instead. The CLI prints one summary line per file (`283_ex1.pdf: OCR 1 ms (cached) | LLM 2323 ms | total 2330 ms | tokens 5310/268 | ~$0.0160 | gpt-4o-2024-11-20 | validation: needs review (0 errors, 5 warnings)`), and the `pipeline_done` log event carries the same fields. The UI's run details show the cost too. Cost uses list prices in `shared/pricing.py`, which the eval also uses; it is an estimate, not billing.
- **Per process.** Counters live in each process. With several uvicorn workers, either scrape each worker, or use `prometheus_client` multiprocess mode (`PROMETHEUS_MULTIPROC_DIR`) so one endpoint aggregates them. In a container platform each replica is scraped on its own, which is the normal setup. `/v1/stats` is per process by design.
- **In production:**
  - **Azure:** on Azure Container Apps or AKS, the Azure Monitor managed service for Prometheus scrapes `/metrics` and Azure Managed Grafana draws the dashboards. The JSON console logs go to Log Analytics, where `request_id` joins a metric spike to the exact turns. Azure OpenAI's own metrics (tokens, 429s) are a cross-check.
  - **Elsewhere:** the same `/metrics` works with any Prometheus and Grafana.
- **Alerts I would set** (initial thresholds, to tune on real traffic):
  - **Error rate:** 5xx above 2% of `/v1/chat` over 5 minutes.
  - **Latency:** p95 of `/v1/chat` above 8 s over 10 minutes. A turn makes 2–3 LLM calls, so a normal p95 is 3–5 s.
  - **Throttling:** `azure_retries_total{error_type="RateLimitError"}` rising for 10 minutes means quota pressure, before users see 503s. Any `azure_failures_total` increase pages someone.
  - **Token spend:** the hourly `llm_tokens_total` rate (times the price) above budget, or 3 times last week's rate at the same hour. This catches a prompt regression or abuse.
  - **Quality drift:** the `off_kb` share of Q&A answers or the rejected-field rate doubling against the 7-day baseline. That is not an outage, but it points at a prompt or KB problem.

---

## Assumptions

**Part 1**
- **Target form:** the required output schema is specific to form 283 (בל/283), so the system targets that form, although the assignment speaks of "National Insurance forms" in general. Any other document still goes through the pipeline without blocking or crashing. It is flagged as "not form 283", checkbox geometry finds nothing to decide, and fields come back empty or flagged. This was tested on the form's instructions page and on an unrelated invoice (`part1/eval/make_non283_samples.py`). Supporting another National Insurance form means a new schema and prompt on the same pipeline, plus checkbox-geometry rules if it has checkboxes. OCR, the layout view, post-processing, validation and the eval harness are reused.
- **Values are kept as written**, in the language written. Nothing is translated or corrected; inconsistencies are reported by validation, never "fixed".
- **ID number:** kept exactly as read, never truncated. On ex1 and ex3, OCR merges the check-digit box (ס״ב) and reads 10 digits. None of the sample IDs pass the Israeli check digit, even counting either 9-digit window, so picking a window would be a guess. A 10-digit read and a failed checksum are **warnings** for human review.
- **Checkbox fields** use the printed Hebrew label of the ticked box, whatever language the form is filled in: `gender` ∈ {זכר, נקבה, ""}, the `accidentLocation` labels (or the free text next to "אחר"), and `healthFundMember` ∈ {כללית, מאוחדת, מכבי, לאומית, "הנפגע אינו חבר בקופת חולים", ""}.
- **`healthFundMember`** comes from section 5 only. When only the generic "member" box is ticked (ex3), it is `""`, because the addressee line "אל קופ״ח" at the top is not section 5.
- **`signature`** is text written on the signature line. The printed ✗ is not a signature, and ex1 and ex2 have none; this was verified on high-resolution crops.
- **`natureOfAccident` / `medicalDiagnoses`:** the form has one combined line, "מהות התאונה (אבחנות רפואיות)". Diagnoses or codes go to `medicalDiagnoses` and a free-text nature to `natureOfAccident`. It is blank on all samples.
- **Phones:** the leading "0" is printed on the form and is part of the number.
- **Finding messages** follow the UI language. Validation emits English text plus a stable code and parameters, and the UI renders Hebrew from templates in `part1/messages.py`. Field paths (e.g. `address.postalCode`) stay as they are. Logs, the CLI and eval outputs keep the English text.

**Part 2**
- **Gender** accepts זכר, נקבה or אחר ("other"). The assignment doesn't restrict it.
- The **HMO card number** must be exactly 9 digits; no checksum is defined for it.
- **Q&A is limited to the user's own HMO.** Questions about another HMO are answered for the user's own fund, or politely declined. Other tiers of the same HMO are shown only when the user asks to compare.
- **The client greeting** is shown by the UI and never sent to the backend. It lists the required details, but it isn't a scripted flow: the LLM still drives the whole collection.
- **Refreshing the page starts a new session.** This is intentional. State lives only in the page's memory (`gr.State`), and the profile contains an ID number and an HMO card number, so nothing is persisted on the device. A possible enhancement is `sessionStorage`, which survives a refresh but is cleared when the tab closes. `localStorage` was deliberately avoided, because it would keep personal identifiers on a possibly shared device indefinitely.

## Limitations and future work
- **Part 1 eval size:** 3 Hebrew forms, 2 scan-like variants and 1 English form, all of one template and all typed. Real scans and phone photos, handwriting, mixed-language forms and filled medical sections are untested; see [What a production eval would add](#evaluation-make-eval).
- **Layout-specific geometry:** the checkbox geometry and the layout prompt assume the form 283 template, so a different template needs its own pairing rules. A natural next step is a **custom Document Intelligence model** trained on labelled 283 forms. It would return fields and checkboxes directly, with the LLM kept for normalisation and validation.
- **Signature detection** relies on OCR text, so a purely graphical signature with no text would be missed. A vision check on the signature region (GPT-4o image input) could detect whether one is present.
- **ada-002 Hebrew retrieval is weak,** and the design compensates with routing. A larger KB would need the scale-out path described above.
- **Rate limits:** under concurrent load the shared deployment returns 429s. Production would need provisioned throughput or a quota increase, per-tenant rate limiting at the API gateway, and possibly a queue for bursts.
- **No authentication** on the API. Production would put it behind an identity provider, add TLS, and keep an audit log without PII.
- **Session persistence** across refreshes is not implemented, by design (see Assumptions); `sessionStorage` is the low-risk option.
- **Deployment:** `docker compose` covers local and demo runs. Production would add a container registry and an orchestrator (e.g. Azure Container Apps) with several backend replicas, Key Vault for secrets instead of `.env`, and central log shipping (e.g. Azure Monitor) for the JSON logs.
