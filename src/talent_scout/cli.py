"""Command-line runner. Also the way to produce the two sample runs."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from langgraph.types import Command

from talent_scout.graph import build_graph
from talent_scout.models import HiringRequest


def _print_questions(payload: dict) -> None:
    print("\nThe agent needs a little more detail:\n")
    for index, question in enumerate(payload.get("questions", []), start=1):
        print(f"  {index}. {question}")
    print()


def _print_plan(payload: dict) -> None:
    plan = payload.get("plan") or {}
    print("\nThe agent plans this search:\n")
    print(f"  Titles: {', '.join(plan.get('title_variants') or [])}")
    print(f"  Location: {plan.get('location')}  (country: {plan.get('country')})")
    print(f"  Newer than: {plan.get('days_back')} days")
    print(f"  Target postings: {plan.get('target_postings')}")
    if plan.get("rationale"):
        print(f"  Why: {plan['rationale']}")
    print()


def _collect_answers(count: int, preset: list[str] | None) -> list[str]:
    answers = list(preset or [])
    while len(answers) < count:
        try:
            answers.append(input(f"Answer {len(answers) + 1}: ").strip())
        except EOFError:
            answers.append("")
    return answers


def _plan_decision(plan_edits: list[str] | None, interactive: bool) -> Any:
    """Approve the plan, or send the edits typed on the command line."""
    if plan_edits:
        text = "; ".join(plan_edits)
        print(f"Resuming with plan edits: {text}")
        return {"edits": text}
    if not interactive:
        print("Plan approved (non-interactive).")
        return {"approve": True}
    try:
        reply = input(
            "Press Enter to approve, or type edits like "
            "'location=Austin; days_back=60': "
        ).strip()
    except EOFError:
        reply = ""
    if reply.lower() in {"", "y", "yes", "approve", "ok"}:
        return {"approve": True}
    return {"edits": reply}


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
    review_plan: bool = True,
    plan_edits: list[str] | None = None,
) -> dict:
    """Run the agent end to end, handling both pauses."""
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
    result = graph.invoke(
        {"request": request, "pause_plan": review_plan}, config=config
    )

    while "__interrupt__" in result:
        pauses = result["__interrupt__"]
        payload = pauses[0].value if pauses else {}
        if "plan" in payload:
            _print_plan(payload)
            reply = _plan_decision(plan_edits, interactive)
            plan_edits = None
        else:
            _print_questions(payload)
            count = len(payload.get("questions", []))
            if answers is not None:
                batch = _collect_answers(count, answers)
                answers = answers[len(batch):]
            elif interactive:
                batch = _collect_answers(count, None)
            else:
                batch = [""] * count
            print(f"Resuming with: {batch}")
            reply = batch
        result = graph.invoke(Command(resume=reply), config=config)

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
    parser.add_argument(
        "--plan-edit",
        action="append",
        default=None,
        help="Edit the search plan at the review pause, e.g. 'location=Austin'. Repeat to add more.",
    )
    parser.add_argument(
        "--no-plan-review",
        action="store_true",
        help="Skip the search plan pause and fetch straight away.",
    )
    parser.add_argument("--non-interactive", action="store_true", help="Do not prompt; approve the plan and send empty answers.")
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
        review_plan=not args.no_plan_review,
        plan_edits=args.plan_edit,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
