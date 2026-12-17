"""Run the evaluation set against the real model and print pass rates.

Usage (with Ollama running):
    python -m evals.run                     # every case once
    python -m evals.run --runs 3            # every case three times (small models vary between runs)
    python -m evals.run --split unseen      # only the cases never used for tuning
    python -m evals.run --case mc_clinic    # one case

Results are also saved to evals/results/ (ignored by git) with the full document and every failure, so a change
to prompts or checks can be compared with the run before it.
"""

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from subsystems.s2_gateway.orchestrator import ErrorEvent, generate
from subsystems.s3_ai.loop import ResultEvent

from evals.cases import CASES, EvalCase
from evals.scoring import SCORES, Score, score

RESULTS_DIR = Path(__file__).parent / "results"


async def run_case(case: EvalCase) -> tuple[Score, str]:
    """Generate one document for a case and score it; returns the score and the document."""
    start = time.perf_counter()
    result: ResultEvent | None = None
    error = ""
    async for event in generate(case.message, language=case.language):
        if isinstance(event, ResultEvent):
            result = event
        elif isinstance(event, ErrorEvent):
            error = event.message
    seconds = time.perf_counter() - start
    if result is None and not error:
        error = "No result."
    if result is not None and result.needs_input:
        error = "Asked questions instead of drafting: " + "; ".join(result.questions)
    document = result.document if result else ""
    return score(case, document, result.template_id if result else "", result.warnings if result else [], error,
                 seconds, len(result.placeholders) if result else 0, len(result.review_issues) if result else 0,
                 date.today()), document


def report(scores: list[Score]) -> None:
    """Print one line per run, then pass rates per score and per split."""
    print(f"\n{'case':28} {'split':7} {'time':>6}  " + " ".join(f"{s[:8]:>8}" for s in SCORES))
    for s in scores:
        marks = " ".join(f"{'ok' if s.passed.get(n) else 'FAIL':>8}" for n in SCORES)
        print(f"{s.case_id:28} {s.split:7} {s.seconds:5.0f}s  {marks}")
    for split in ("dev", "unseen"):
        group = [s for s in scores if s.split == split]
        if not group:
            continue
        print(f"\n{split}: {sum(s.all_passed for s in group)}/{len(group)} runs passed every score")
        for name in SCORES:
            print(f"  {name:12} {sum(s.passed.get(name, False) for s in group):>3}/{len(group)}")
    failures = [s for s in scores if not s.all_passed]
    if failures:
        print("\nWhat failed:")
        for s in failures:
            for name, problems in s.details.items():
                print(f"  {s.case_id} / {name}: " + " | ".join(problems)[:300])


async def main(args: argparse.Namespace) -> int:
    """Run the chosen cases and save the results; the exit code is 1 if any run failed."""
    cases = [c for c in CASES if (args.split == "all" or c.split == args.split) and (not args.case or c.id == args.case)]
    if not cases:
        print("No cases match.")
        return 2
    scores: list[Score] = []
    saved = []
    for run in range(args.runs):
        for case in cases:
            print(f"run {run + 1}/{args.runs}: {case.id} ...", flush=True)
            result, document = await run_case(case)
            scores.append(result)
            saved.append({**asdict(result), "run": run + 1, "document": document})
    report(scores)
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved to {path}")
    return 0 if all(s.all_passed for s in scores) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Grimoire's evaluation set against the real model.")
    parser.add_argument("--runs", type=int, default=1, help="How many times to run each case.")
    parser.add_argument("--split", choices=["dev", "unseen", "all"], default="all")
    parser.add_argument("--case", help="Run only the case with this id.")
    sys.exit(asyncio.run(main(parser.parse_args())))
