.PHONY: install smoke test lint part1 extract

install:  ## Create the venv (Python 3.12) and install all dependencies
	uv sync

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
