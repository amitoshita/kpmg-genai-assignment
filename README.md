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

## Part 1: Evaluation

`make eval` runs the full pipeline (OCR → GPT → postprocessing → validation) 3 times per document per model and compares every one of the 35 leaf fields with hand-labelled ground truth. Results are in [`part1/eval/results/latest.md`](part1/eval/results/latest.md), and every run is saved as JSON next to it.

**What is measured, and how small the sample is.** Accuracy comes from **3 filled sample forms** plus **2 robustness variants** of ex1: page 1 rendered to a 150-DPI JPG, and a 200-DPI JPG rotated 2° to imitate a skewed scan. That is 5 inputs and 175 field comparisons per run, all from one template, all filled in typed Hebrew. Read the numbers as "the pipeline handles these forms correctly and consistently", not as a statistically meaningful accuracy estimate. With this sample, 100% means "no errors observed", not "error rate below some bound".

**Ground truth.** The labels were drafted from the model output, then corrected and signed off by a person against the page images in `part1/eval/ground_truth/img/`, never against the PDF text layer. `manifest.json` records the review. The eval refuses unreviewed labels unless `--allow-draft` is passed, and draft runs are marked DRAFT. Labels follow the same "as written" rules as extraction. Inconsistent dates, 10-digit IDs and 6-digit postal codes stay as they appear on the form, so the eval measures reading accuracy and not data cleaning.

**Scoring.**
- **Strict (exact):** equal after Hebrew normalisation (NFC, ״→", ׳→', niqqud and bidi marks stripped, whitespace collapsed). Numeric fields (ID, phones, postal code, house numbers, date parts) are compared digit by digit.
- **Lenient:** strict, or a fuzzy similarity of at least 90 for the four long free-text fields (`jobType`, `accidentAddress`, `accidentDescription`, `injuredBodyPart`). This forgives a dropped full stop or a doubled space, but not a different word. Both scores are reported. In this run they are identical, so no result depends on leniency.
- **Error types:** each error is classified as *missed* (the form has a value, the model returned ""), *hallucinated* (the form is blank, the model returned text) or *wrong*.

| Metric (3 runs × 5 inputs) | gpt-4o | gpt-4o-mini |
|---|---|---|
| Accuracy, 3 original forms (strict = lenient) | **100%** | 97.1% |
| Accuracy, JPG 150 DPI / rotated JPG | 100% / 100% | 91.4% / 94.3% |
| Identical output across the 3 runs | 100% | 100% |
| LLM latency p50 | ~2.1 s | ~2.8 s |
| Est. cost per form (list prices) | ~$0.016 | ~$0.001 |
| Model errors also flagged by validation (without ground truth) | none to flag | 24 / 24 |

**Model choice: GPT-4o.** Mini makes the same two mistakes on every run:
- It puts the printed label "חתימה X", or the applicant's name, into `signature`.
- It reorders birth-date digits (02/02 read as 20/02).

Mini isn't faster here either. At about 1.6¢ per form, GPT-4o's accuracy is worth the cost. A cost-sensitive deployment could run mini first and escalate to GPT-4o whenever validation raises a warning. On this sample, validation flagged every mini error.

**What a production eval would add.**
- **More forms:** dozens to hundreds of real forms, so accuracy can be reported per field with confidence intervals, and errors can be reported by category.
- **English-filled forms**, plus forms that mix Hebrew and English. The English path is implemented but has not been measured.
- **Real scans and phone photos:** noise, shadows, perspective, folds, low-resolution faxes, and larger rotations than the 2° used here.
- **Handwriting variety:** different hands, digits crossing box borders, corrections, and stamps over fields.
- **Harder cases:** checkbox edge cases (several boxes ticked, "אחר" with free text) and filled-in medical sections, which are blank on all the samples.
- **Validation precision:** how often warnings fire on correct values. The sample measures only how many errors validation catches.
- **Regression tracking:** a fixed eval set run in CI on every prompt or model change, since every result already records the prompt version.

## Part 2: Design decisions

*(Expanded in the final README pass; the key decisions so far.)*

- **Retrieval is routed by the model through a tool, then filtered by metadata, then ranked semantically.** The Q&A model must call `search_services` with exact category/service names from the 36-entry catalog (strict enums) and a short Hebrew keyword query. The server applies a hard filter to the user's HMO and tier, then to the named services, and ranks by ada-002 cosine similarity. The reason is measured, not assumed. On this Hebrew KB, ada-002 similarities are compressed into 0.80–0.92. An off-topic query ("knee replacement", 0.854) scores higher than the correct match for "fillings" (0.818), so a similarity threshold can't decide what is covered. Full questions retrieve worse than keywords, and English queries worse still. The measurements are in [`docs/retrieval_probe.md`](docs/retrieval_probe.md).
- **Structural chunking.** One chunk per category × service × HMO × tier (324), plus one overview per category. Each chunk is a complete fact with its metadata, so filtering by HMO and tier is exact. The values are kept verbatim from the HTML.
- **Collection is driven only by the LLM, and the server is the authority.** The model extracts details through `update_user_info` and asks for whatever is still missing. The server validates every value and returns the accepted, rejected and still-missing fields. Confirmation is accepted only after the user has seen the complete summary.
- **Statelessness.** The client sends its full state with every request. The server re-validates it every time, because client-held state is untrusted.
