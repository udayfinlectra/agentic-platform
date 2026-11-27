"""Try the URS stage on its own (uses the configured LLM vendor; this costs tokens).

    python -m platform_core.stages.run_urs --need "Employees request leave; managers approve" --out runs/try-urs

Writes urs.json, urs_validation.json and urs-draft.md to --out. No gate, no scheduler.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from ..llm import default_gateway
from .callers import GatewayCaller
from .urs import URSInput, URSStage, render_markdown


async def _main(need: str, out: Path, context: str) -> None:
    outcome = await URSStage(GatewayCaller(default_gateway())).run(URSInput(out.name, need, context), run_id=out.name)
    out.mkdir(parents=True, exist_ok=True)
    (out / "urs.json").write_text(json.dumps(outcome.urs, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "urs_validation.json").write_text(json.dumps(outcome.report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "urs-draft.md").write_text(render_markdown(outcome.urs, outcome.report), encoding="utf-8")
    print(f"{len(outcome.urs['requirements'])} requirements, {len(outcome.urs['open_questions'])} open questions, "
          f"verdict {outcome.report['verdict']}, attempts {outcome.attempts}, cost ${outcome.cost_usd:.4f}")
    print("\n".join(outcome.calls))
    print(f"written to {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the URS stage once")
    parser.add_argument("--need", required=True)
    parser.add_argument("--context", default="")
    parser.add_argument("--out", default="runs/try-urs")
    args = parser.parse_args()
    asyncio.run(_main(args.need, Path(args.out), args.context))


if __name__ == "__main__":
    main()
