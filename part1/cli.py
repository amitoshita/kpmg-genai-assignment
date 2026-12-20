"""Command-line entry point: extract one or more forms and print/write the JSON.

    uv run python -m part1.cli phase1_data/283_ex1.pdf [--model gpt-4o-mini] [--out-dir out/]
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from part1.pipeline import ExtractionPipeline
from shared.azure_clients import Deployments, make_document_intelligence_client, make_openai_client
from shared.config import REPO_ROOT, get_settings
from shared.logging import setup_logging


async def main(files: list[Path], model: str, out_dir: Path | None) -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_dir, filename="part1.jsonl")
    deployments = Deployments.from_settings(settings)
    deployment = {"gpt-4o": deployments.gpt4o, "gpt-4o-mini": deployments.gpt4o_mini}[model]
    di, oai = make_document_intelligence_client(settings), make_openai_client(settings)
    pipeline = ExtractionPipeline(di, oai, max_retries=settings.max_retries,
                                  ocr_cache_dir=REPO_ROOT / ".cache" / "ocr_by_hash")
    try:
        for path in files:
            result = await pipeline.run(path.read_bytes(), deployment, source=path.name)
            print(result.summary_line(path.name), file=sys.stderr if out_dir is None else sys.stdout, flush=True)
            payload = {
                "form": result.form.model_dump(),
                "postprocess_notes": [n.__dict__ for n in result.notes],
                "uncertain_fields": result.uncertain_fields,
                "validation": result.validation.to_dict(),
                "timings_ms": result.timings_ms,
                "tokens": result.extraction.usage.__dict__,
                "prompt_version": result.extraction.prompt_version,
                "cost_usd_estimate": result.cost_usd,
            }
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            if out_dir:
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / f"{path.stem}.{model}.json").write_text(text, encoding="utf-8")
            else:
                print(text)
    finally:
        await di.close()
        await oai.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--model", choices=["gpt-4o", "gpt-4o-mini"], default="gpt-4o")
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    asyncio.run(main(args.files, args.model, args.out_dir))
