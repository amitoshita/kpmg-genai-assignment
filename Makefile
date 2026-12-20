.PHONY: install requirements smoke test lint part1 extract eval eval-draft backend frontend demo eval-qa

install:  ## Create the venv (Python 3.12) and install all dependencies
	uv sync

requirements:  ## Regenerate requirements.txt (runtime deps, pinned from uv.lock) for pip users
	uv export --no-dev --no-hashes --format requirements-txt --no-emit-project -o requirements.txt

smoke:  ## Ping every Azure deployment + Document Intelligence (needs .env)
	uv run python -m scripts.smoke

test:  ## Unit + contract tests; no Azure access needed
	uv run pytest -q

lint:
	uv run ruff check .

part1:  ## Gradio UI for form 283 extraction on http://localhost:7860
	uv run python -m part1.app

extract:  ## CLI extraction of the sample forms -> .cache/runs/*.json  (MODEL=gpt-4o-mini to switch)
	uv run python -m part1.cli phase1_data/283_ex1.pdf phase1_data/283_ex2.pdf phase1_data/283_ex3.pdf \
		--model $(or $(MODEL),gpt-4o) --out-dir .cache/runs

eval:  ## Part 1 eval: both models x 3 runs + robustness variants (needs reviewed ground truth)
	uv run python -m part1.eval.run_eval --models gpt-4o gpt-4o-mini --runs 3

eval-draft:  ## Same, against unreviewed ground truth; results are marked DRAFT
	uv run python -m part1.eval.run_eval --models gpt-4o gpt-4o-mini --runs 3 --allow-draft

backend:  ## Part 2 chatbot API on http://localhost:8000 (OpenAPI docs at /docs); PORT=... to change
	uv run uvicorn part2.backend.main:app --port $(or $(PORT),8000)

frontend:  ## Part 2 Gradio UI on http://localhost:7861 (needs `make backend` running)
	uv run python -m part2.frontend.app

demo:  ## Scripted HE + EN conversations against the running backend -> .cache/transcripts/
	uv run python -m scripts.chat_client he && uv run python -m scripts.chat_client en

eval-qa:  ## Part 2 Q&A eval: 19 cases x 3 runs through the real API (in-process), results -> part2/eval/results/
	uv run python -m part2.eval.run_qa_eval --runs 3 --concurrency 3
