"""Focused checks for the logic that does not need a network or an API key."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from talent_scout.graph import (  # noqa: E402
    apply_answers,
    apply_plan_edits,
    build_graph,
    detect_ambiguity,
)
from talent_scout.jobs_api import dedupe  # noqa: E402
from talent_scout.models import HiringRequest, PostingSkills, RawPosting, SearchPlan  # noqa: E402
from talent_scout.salary import compute_pay_stats, normalise  # noqa: E402
from talent_scout.skills import merge_skill_counts  # noqa: E402


def _posting(**kw) -> RawPosting:
    base = dict(
        id=kw.get("id", "1"),
        title=kw.get("title", "Data Analyst"),
        company=kw.get("company", "Acme"),
        location=kw.get("location", "Bangalore, India"),
        description=kw.get("description", "SQL and Python. $90,000 - $110,000 a year."),
        created=datetime.now(timezone.utc) - timedelta(days=3),
        salary_min=kw.get("salary_min"),
        salary_max=kw.get("salary_max"),
    )
    return RawPosting(**base)


def test_clear_request_skips_pause() -> None:
    request = HiringRequest(role="Data Analyst", location="Bangalore", currency="INR")
    assert detect_ambiguity(request) == []


def test_ambiguous_request_asks() -> None:
    request = HiringRequest(role="Engineer", location="Texas")
    questions = detect_ambiguity(request)
    assert 1 <= len(questions) <= 3
    assert any("Engineer" in q for q in questions)
    assert any("Texas" in q for q in questions)


def test_answers_merge_into_request() -> None:
    request = HiringRequest(role="Engineer", location="Texas")
    questions = detect_ambiguity(request)
    updated, _assumptions, _warnings = apply_answers(
        request, questions, ["software engineer", "Austin", "mid-level"]
    )
    assert updated.role.lower().startswith("software")
    assert updated.location == "Austin"
    assert updated.seniority == "mid-level"


def test_vague_answer_becomes_assumption_not_crash() -> None:
    request = HiringRequest(role="Engineer", location="Texas")
    questions = detect_ambiguity(request)
    updated, assumptions, _ = apply_answers(request, questions, ["not sure", "not sure"])
    assert updated.role == "Engineer"
    assert assumptions


def _plan() -> SearchPlan:
    return SearchPlan(
        title_variants=["Data Analyst"],
        location="Bangalore",
        country="in",
        days_back=30,
        target_postings=40,
    )


def test_plan_approval_keeps_the_plan() -> None:
    plan = _plan()
    for reply in ({"approve": True}, "", "y", True, None):
        updated, changes, problems = apply_plan_edits(plan, reply)
        assert updated == plan
        assert changes == [] and problems == []


def test_plan_edits_change_the_search() -> None:
    plan = _plan()
    updated, changes, problems = apply_plan_edits(
        plan, {"edits": "location=Austin; days_back=90; target_postings=500; titles=Data Analyst, BI Analyst"}
    )
    assert updated.location == "Austin"
    assert updated.country == "us"  # country follows the new location
    assert updated.days_back == 90
    assert updated.target_postings <= 200  # clamped to the hard limit
    assert updated.title_variants == ["Data Analyst", "BI Analyst"]
    assert len(changes) == 4 and problems == []


def test_bad_plan_edit_is_reported_and_ignored() -> None:
    plan = _plan()
    updated, changes, problems = apply_plan_edits(plan, "colour=red; days_back=soon")
    assert updated == plan and changes == []
    assert len(problems) == 2


def test_graph_has_both_pauses() -> None:
    nodes = set(build_graph().get_graph().nodes)
    assert {"clarify", "review_plan", "fetch"} <= nodes


def test_dedupe_removes_same_posting() -> None:
    a = _posting(id="1", title="Data Analyst", company="Acme")
    b = _posting(id="2", title="Business Analyst", company="Globex")
    kept, removed = dedupe([a, b, a])
    assert len(kept) == 2
    assert removed == 1
    # Same title, company and location from a different source is a duplicate too.
    c = _posting(id="3", title="Data Analyst", company="Acme")
    kept2, removed2 = dedupe([a, c])
    assert len(kept2) == 1 and removed2 == 1


def test_hourly_salary_is_annualised() -> None:
    posting = _posting(salary_min=45, salary_max=55, description="Pay is $45 - $55 per hour")
    record = normalise(posting, "USD")
    assert record is not None
    assert record.was_hourly
    assert record.annual_min == 45 * 2080


def test_pay_stats_and_disclosure() -> None:
    postings = [
        _posting(id="1", salary_min=90000, salary_max=110000),
        _posting(id="2", salary_min=100000, salary_max=120000),
        _posting(id="3", description="SQL and Python work."),
        _posting(id="4", description="Excel reporting."),
    ]
    stats = compute_pay_stats(postings, "USD")
    assert stats.disclosed_count == 2
    assert stats.disclosure_share == 0.5
    assert stats.median == 105000
    assert stats.p25 == 102500
    assert stats.p75 == 107500


def test_missing_salary_returns_none() -> None:
    assert normalise(_posting(description="No pay listed")) is None


def test_pay_read_from_description_text() -> None:
    """Markets like India send no structured pay, so the text is parsed."""
    record = normalise(_posting(description="Pay: $60,000 - $80,000 a year."))
    assert record is not None
    assert record.annual_min == 60000 and record.annual_max == 80000


def test_skills_count_once_per_posting_and_merge_variants() -> None:
    entries = [
        PostingSkills(posting_id="1", skills=["Postgres", "Python"]),
        PostingSkills(posting_id="2", skills=["PostgreSQL", "python", "SQL"]),
        PostingSkills(posting_id="3", skills=["Postgres", "Python"]),
        # A duplicate entry for the same posting must not double count.
        PostingSkills(posting_id="3", skills=["Python"]),
    ]
    counts = {s.skill: s.count for s in merge_skill_counts(entries, 3)}
    assert counts["PostgreSQL"] == 3
    assert counts["Python"] == 3
    assert counts["SQL"] == 1


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {name}: {exc}")
    raise SystemExit(1 if failures else 0)
