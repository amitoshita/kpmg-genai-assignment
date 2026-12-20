# One image for all three services (backend, frontend, part1); docker-compose.yml picks the command.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    GRADIO_ANALYTICS_ENABLED=False

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /bin/

WORKDIR /app

# Dependencies first (cached layer): locked versions, runtime only.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

# Application code and data. Secrets are NOT baked in: .env is excluded by .dockerignore and
# provided at runtime by docker compose (env_file).
COPY shared ./shared
COPY part1 ./part1
COPY part2 ./part2
COPY scripts ./scripts
COPY phase1_data ./phase1_data
COPY phase2_data ./phase2_data

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/logs /app/.cache \
    && chown -R app /app/logs /app/.cache
USER app

ENV PATH="/app/.venv/bin:$PATH" \
    SERVER_HOST=0.0.0.0

EXPOSE 8000 7860 7861
CMD ["uvicorn", "part2.backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
