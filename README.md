# KPMG GenAI Assessment

Two parts, one repo:

1. **Form 283 field extraction:** Azure Document Intelligence (layout OCR) + Azure OpenAI structured outputs → the exact JSON schema, with a validation report and an eval harness.
2. **HMO services chatbot:** a stateless FastAPI microservice with an LLM-driven info-collection phase and grounded Q&A over the HTML knowledge base. Gradio frontend.

The original assignment text is in [`ASSIGNMENT.md`](ASSIGNMENT.md). This README is completed in the final milestone (architecture, design decisions, eval results).

## Setup

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is pinned and installed by uv.

```bash
make install            # uv sync
cp .env.example .env    # fill in Azure endpoint/keys/deployment names
make smoke              # verifies every Azure deployment + Document Intelligence
make test               # unit/contract tests, no Azure access needed
```

Only the native SDKs are used (`openai` with `AsyncAzureOpenAI`, and `azure-ai-documentintelligence`). There is no LangChain or LlamaIndex.

## Layout

```
shared/   config (pydantic-settings), Azure client factories, retry/backoff, JSON logging, prompt loader, Hebrew text utils
part1/    form 283 extraction (milestones 1-2)
part2/    chatbot backend + frontend (milestones 3-4)
scripts/  smoke test
tests/    pytest
```
