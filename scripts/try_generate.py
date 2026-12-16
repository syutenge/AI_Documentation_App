"""Try the AI loop from the terminal without the web interface.

Usage (from the project root, with the venv active):
    python -m scripts.try_generate "I need leave from 5 to 7 January 2027 for a family trip"
"""

import asyncio
import sys
import time

from subsystems.s2_gateway.orchestrator import ErrorEvent, generate
from subsystems.s3_ai.loop import ResultEvent, StepEvent, TokenEvent

DEFAULT_REQUEST = "Write a leave request: annual leave from 5 to 7 January 2027 for a family trip. Ali covers my work."


async def main(request: str) -> None:
    """Run one request through the loop and print each step, the streamed document and the result."""
    start = time.perf_counter()
    async for event in generate(request):
        if isinstance(event, StepEvent):
            detail = f" - {event.detail}" if event.detail else ""
            print(f"\n[{time.perf_counter() - start:5.1f}s] {event.step.upper()}: {event.state}{detail}", flush=True)
        elif isinstance(event, TokenEvent):
            if event.reset:
                print("\n--- document (streaming) ---", flush=True)
            print(event.text, end="", flush=True)
        elif isinstance(event, ResultEvent):
            print("\n\n=========== RESULT ===========")
            print("Reply:", event.reply)
            if event.needs_input:
                print("Questions:", *event.questions, sep="\n  - ")
                return
            print("Template:", event.template_id, "| Title:", event.title)
            print("Unresolved problems:", event.unresolved_problems or "none")
            print("Placeholders:", event.placeholders or "none")
            print("Review:", event.review_summary)
            for issue in event.review_issues:
                print(f"  [{issue.severity}] {issue.problem} -> {issue.suggestion}")
            print("\n--- final document ---\n" + event.document)
        elif isinstance(event, ErrorEvent):
            print("\nERROR:", event.message)
    print(f"\nTotal time: {time.perf_counter() - start:.1f}s")


if __name__ == "__main__":
    asyncio.run(main(" ".join(sys.argv[1:]) or DEFAULT_REQUEST))
