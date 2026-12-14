"""Markdown rendering for the market brief."""

from __future__ import annotations

from talent_scout.models import MarketBrief
from talent_scout.salary import format_money

CONFIDENCE_MARK = {"High": "**High**", "Medium": "Medium", "Low": "Low"}


def brief_to_markdown(brief: MarketBrief) -> str:
    """Render a MarketBrief as a readable Markdown document."""
    request = brief.request
    pay = brief.pay
    demand = brief.demand
    # Fewer than 10 disclosed salaries is too thin to put in a table cell.
    thin = pay.disclosed_count < 10
    thin_note = " - too few to quote" if thin else ""
    lines: list[str] = []

    title = f"# Talent Market Brief: {request.role}"
    if request.location:
        title += f" in {request.location}"
    lines += [title, ""]

    meta = [
        f"**Seniority:** {request.seniority or 'not specified'}",
        f"**Work mode:** {request.work_mode}",
        f"**Generated:** {brief.generated_at:%Y-%m-%d %H:%M UTC}",
    ]
    lines += [" | ".join(meta), "", "## Summary", "", brief.summary, ""]

    lines += ["## Market snapshot", "", "| Metric | Value |", "| --- | --- |"]
    lines += [
        f"| Relevant postings analysed | {demand.postings_analysed} |",
        f"| Median posting age | {demand.median_age_days if demand.median_age_days is not None else 'n/a'} days |",
        f"| Median pay ({pay.currency}/year) | {_pay_cell(pay.median, pay.currency, thin)} |",
        f"| Middle 50% pay | {_pay_range(pay, thin)} |",
        f"| Postings that disclose pay | {pay.disclosure_share:.0%} ({pay.disclosed_count}){thin_note} |",
        "",
    ]

    if demand.top_employers:
        lines += ["**Top hiring employers:** " + ", ".join(
            f"{e.employer} ({e.count})" for e in demand.top_employers
        ), ""]

    if brief.top_skills:
        lines += ["## Most requested skills", "", "| Skill | Postings | Share |", "| --- | --- | --- |"]
        for skill in brief.top_skills:
            lines.append(f"| {skill.skill} | {skill.count} | {skill.share:.0%} |")
        lines.append("")

    lines += ["## Insights", ""]
    for insight in brief.insights:
        mark = CONFIDENCE_MARK.get(insight.confidence.value, insight.confidence.value)
        lines.append(
            f"- {insight.text}  \n  Confidence: {mark} | Postings behind it: {insight.evidence_count}"
        )
        if insight.caveat:
            lines.append(f"  Caveat: {insight.caveat}")
    lines.append("")

    rec = brief.recommendations
    lines += [
        "## Recommendations",
        "",
        f"- **Suggested job title:** {rec.job_title}",
        f"- **Salary band:** {rec.salary_band}",
        "- **Lead the job description with:** " + ", ".join(rec.top_skills),
        "",
        "## Hiring outlook",
        "",
        f"**{brief.outlook.outlook.value}** — {brief.outlook.reason}",
        "",
        "## Run notes",
        "",
    ]

    notes = brief.run_notes
    if notes.questions_asked:
        lines.append("**Questions asked and answers given:**")
        for i, question in enumerate(notes.questions_asked):
            answer = notes.answers_given[i] if i < len(notes.answers_given) else "(no answer)"
            lines.append(f"{i + 1}. {question} -> *{answer}*")
        lines.append("")
    else:
        lines += ["No clarifying questions were needed.", ""]

    lines += [
        f"- Postings fetched: {notes.postings_fetched}",
        f"- Postings analysed: {notes.postings_analysed}",
        f"- Duplicates removed: {notes.duplicates_removed}",
        f"- Search broaden attempts: {notes.broaden_attempts}",
        f"- Search titles used: {', '.join(brief.search_plan.title_variants)}",
        f"- Date window: last {brief.search_plan.days_back} days",
    ]
    if notes.assumptions:
        lines += ["", "**Assumptions:**"] + [f"- {a}" for a in notes.assumptions]
    if notes.warnings:
        lines += ["", "**Warnings:**"] + [f"- {w}" for w in notes.warnings]

    lines += ["", "---", "", "_Every count in this brief comes from the postings listed in the run JSON._", ""]
    return "\n".join(lines)


def _pay_cell(median: float | None, currency: str, thin: bool) -> str:
    if thin or median is None:
        return "not enough disclosed pay"
    return format_money(median, currency)


def _pay_range(pay, thin: bool) -> str:
    if thin or pay.p25 is None or pay.p75 is None:
        return "not enough disclosed pay"
    return f"{format_money(pay.p25, pay.currency)} - {format_money(pay.p75, pay.currency)}"
