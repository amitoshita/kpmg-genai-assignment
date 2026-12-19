"""Connectivity smoke test for every Azure resource the project uses.

Checks: both chat deployments, the embedding deployment, and Document Intelligence.
Prints only pass/fail, latency and non-secret metadata. Exit code 1 if anything fails.

    uv run python -m scripts.smoke
"""

import asyncio
import sys
import time
from collections.abc import Awaitable, Callable

from shared.azure_clients import Deployments, make_document_intelligence_client, make_openai_client
from shared.config import REPO_ROOT, get_settings
from shared.retry import with_retry


async def _check(name: str, call: Callable[[], Awaitable[str]], max_retries: int) -> bool:
    started = time.perf_counter()
    try:
        detail = await with_retry(call, operation=f"smoke:{name}", max_retries=max_retries)
        print(f"  PASS  {name:<28} {round((time.perf_counter() - started) * 1000):>6} ms  {detail}")
        return True
    except Exception as exc:  # report and continue so every resource is checked
        print(f"  FAIL  {name:<28} {type(exc).__name__}: {str(exc)[:160]}")
        return False


async def main() -> int:
    settings = get_settings()
    missing = settings.missing_azure_settings()
    if missing:
        print(f"Missing settings in .env: {', '.join(missing)}")
        return 1

    deployments = Deployments.from_settings(settings)
    openai_client = make_openai_client(settings)
    di_client = make_document_intelligence_client(settings)
    retries = min(settings.max_retries, 2)

    def chat(deployment: str) -> Callable[[], Awaitable[str]]:
        async def call() -> str:
            resp = await openai_client.chat.completions.create(
                model=deployment, messages=[{"role": "user", "content": "Reply with: ok"}], max_tokens=5,
            )
            return f"model={resp.model} tokens={resp.usage.total_tokens if resp.usage else '?'}"
        return call

    async def embedding() -> str:
        resp = await openai_client.embeddings.create(model=deployments.embedding, input=["בדיקה"])
        return f"dim={len(resp.data[0].embedding)}"

    async def document_intelligence() -> str:
        # Smallest real call: analyze one page of the blank form with prebuilt-layout.
        pdf = (REPO_ROOT / "phase1_data" / "283_raw.pdf").read_bytes()
        poller = await di_client.begin_analyze_document(
            "prebuilt-layout", body=pdf, pages="1", content_type="application/octet-stream",
        )
        result = await poller.result()
        return f"pages={len(result.pages)} api_version={result.api_version}"

    print(f"Azure OpenAI api_version={settings.azure_openai_api_version}")
    checks = [
        ("chat:" + deployments.gpt4o, chat(deployments.gpt4o)),
        ("chat:" + deployments.gpt4o_mini, chat(deployments.gpt4o_mini)),
        ("embedding:" + deployments.embedding, embedding),
        ("document-intelligence", document_intelligence),
    ]
    try:
        results = [await _check(name, call, retries) for name, call in checks]
    finally:
        await openai_client.close()
        await di_client.close()
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
