"""Command-line runner. Also the way to produce the two sample runs."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from langgraph.types import Command

from talent_scout.graph import build_graph
from talent_scout.models import HiringRequest

PROMPTS: dict[str, str] = {}


def _print_interrupt(payload: dict) -> None:
    print("\nThe agent needs a little more detail:\n")
    for index, question in enumerate(payload.get("questions", []), start=1):
        print(f"  {index}. {question}")
    print()


def _collect_answers(count: int, preset: list[str] | None) -> list[str]:
    answers = list(preset or [])
    while len(answers) < count:
        try:
            answers.append(input(f"Answer {len(answers) + 1}: ").strip())
        except EOFError:
            answers.append("")
    return answers


def run(
    role: str,
    location: str,
    seniority: str | None = None,
    work_mode: str = "any",
    currency: str = "USD",
    thread_id: str | None = None,
    answers: list[str] | None = None,
    out_dir: Path | None = None,
    interactive: bool = True,
) -> dict:
    """Run the agent end to end, handling at most one clarifying pause."""
    thread_id = thread_id or f"run-{uuid.uuid4().hex[:8]}"
    request = HiringRequest(
        role=role,
        location=location,
        seniority=seniority,
        work_mode=work_mode,  # type: ignore[arg-type]
        currency=currency,
    )
    graph = build_graph()
    config = {"configurable": {"thread_id": thread_id}}

    print(f"Thread: {thread_id}")
    result = graph.invoke({"request": request}, config=config)

    while "__interrupt__" in result:
        pauses = result["__interrupt__"]
        payload = pauses[0].value if pauses else {}
        _print_interrupt(payload)
        count = len(payload.get("questions", []))
        if answers is not None:
            batch = _collect_answers(count, answers)
            answers = answers[len(batch):]
        elif interactive:
            batch = _collect_answers(count, None)
        else:
            batch = [""] * count
        print(f"Resuming with: {batch}")
        result = graph.invoke(Command(resume=batch), config=config)

    brief = result.get("brief")
    if brief is None:
        print("No brief was produced. Warnings:", result.get("run_notes"), file=sys.stderr)
        return {"thread_id": thread_id, "brief": None}

    out_dir = out_dir or Path("runs")
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{thread_id}.json"
    md_path = out_dir / f"{thread_id}.md"
    json_path.write_text(brief.model_dump_json(indent=2), encoding="utf-8")
    md_path.write_text(brief.to_markdown(), encoding="utf-8")

    print("\n" + brief.to_markdown())
    print(f"\nSaved: {json_path} and {md_path}")
    return {"thread_id": thread_id, "brief": brief, "json": str(json_path), "md": str(md_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Talent Market Scout Agent")
    parser.add_argument("role")
    parser.add_argument("location")
    parser.add_argument("--seniority", default=None)
    parser.add_argument("--work-mode", default="any", choices=["remote", "hybrid", "onsite", "any"])
    parser.add_argument("--currency", default="USD")
    parser.add_argument("--thread", default=None)
    parser.add_argument("--out-dir", default="runs")
    parser.add_argument(
        "--answer",
        action="append",
        default=None,
        help="Pre-set answer for a clarifying question. Use once per question.",
    )
    parser.add_argument("--non-interactive", action="store_true", help="Do not prompt; send empty answers.")
    args = parser.parse_args(argv)

    run(
        role=args.role,
        location=args.location,
        seniority=args.seniority,
        work_mode=args.work_mode,
        currency=args.currency,
        thread_id=args.thread,
        answers=args.answer,
        out_dir=Path(args.out_dir),
        interactive=not args.non_interactive,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
