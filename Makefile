.PHONY: install smoke test lint

install:  ## Create the venv (Python 3.12) and install all dependencies
	uv sync

smoke:  ## Ping every Azure deployment + Document Intelligence (needs .env)
	uv run python -m scripts.smoke

test:  ## Unit + contract tests; no Azure access needed
	uv run pytest -q

lint:
	uv run ruff check .
