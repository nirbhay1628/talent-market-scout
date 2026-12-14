"""The LangGraph agent: state, nodes, routing, and the human-in-the-loop pause."""

from __future__ import annotations

import operator
import time
from datetime import datetime, timezone
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from talent_scout import prompts
from talent_scout.config import get_settings
from talent_scout.jobs_api import (
    JobsAPIError,
    dedupe,
    fetch_postings,
    infer_country,
    search_jobs,
    trim_to_limit,
)
from talent_scout.llm import get_chat_model, invoke_with_retry
from talent_scout.models import (
    BatchSummary,
    BriefNarrative,
    Confidence,
    DemandStats,
    EmployerCount,
    HiringRequest,
    Insight,
    MarketBrief,
    Outlook,
    OutlookVerdict,
    PayStats,
    PostingSkills,
    RawPosting,
    Recommendation,
    RunNotes,
    SearchPlan,
    SkillCount,
    SkillExtraction,
)
from talent_scout.salary import compute_pay_stats, format_money, infer_currency
from talent_scout.skills import merge_skill_counts


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------
class ScoutState(TypedDict, total=False):
    """Everything the graph knows. One field per step, so each node is testable.

    postings and skill_entries use additive reducers so batched work can be
    merged without losing earlier results.
    """

    request: HiringRequest
    questions: list[str]
    answers: list[str]
    search_plan: SearchPlan
    pause_plan: bool
    broaden_count: int
    postings: Annotated[list[RawPosting], operator.add]
    skill_entries: Annotated[list[PostingSkills], operator.add]
    demand: DemandStats
    pay: PayStats
    top_skills: list[SkillCount]
    brief: MarketBrief
    run_notes: RunNotes
    stage: str


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
BROAD_ROLES = {
    "engineer", "developer", "manager", "analyst", "consultant", "designer",
    "scientist", "technician", "specialist", "architect", "associate", "lead",
}

ROLE_EXAMPLES = {
    "engineer": "software, civil, mechanical or data engineering",
    "developer": "web, mobile, backend or full-stack",
    "manager": "people management, project or product",
    "analyst": "data, business, financial or security",
    "consultant": "technology, management or domain",
    "designer": "product, UX or graphic",
    "scientist": "data, research or computer",
}

BROAD_LOCATIONS = {
    "texas", "california", "new york", "florida", "illinois", "washington",
    "georgia", "arizona", "massachusetts", "colorado", "ohio", "michigan",
    "pennsylvania", "new jersey", "north carolina", "virginia", "usa", "us",
    "united states", "india", "uk", "united kingdom", "canada", "australia",
    "anywhere", "remote", "",
}

VAGUE_ANSWERS = {
    "", "not sure", "unsure", "dont know", "don't know", "any", "anything",
    "whatever", "no idea", "idk", "n/a", "na", "-",
}


def _new_notes() -> RunNotes:
    return RunNotes()


def _notes(state: ScoutState) -> RunNotes:
    notes = state.get("run_notes")
    return notes.model_copy(deep=True) if notes else _new_notes()


def _is_broad_role(role: str) -> bool:
    words = [w for w in role.lower().replace("-", " ").split() if w]
    if not words:
        return True
    broad = [w for w in words if w in BROAD_ROLES]
    if not broad:
        return False
    remaining = [w for w in words if w not in BROAD_ROLES and w not in ("senior", "junior", "lead", "staff", "principal", "sr", "jr")]
    return len(remaining) == 0


def _is_vague_location(location: str) -> bool:
    return location.strip().lower() in BROAD_LOCATIONS


def detect_ambiguity(request: HiringRequest) -> list[str]:
    """Return 1-3 targeted questions, or [] when the request is clear."""
    questions: list[str] = []
    if _is_broad_role(request.role):
        examples = ROLE_EXAMPLES.get(request.role.strip().lower(), "for example two or three job titles")
        questions.append(
            f"Which kind of {request.role.strip()} do you mean ({examples})?"
        )
    if _is_vague_location(request.location):
        place = request.location.strip() or "the location"
        questions.append(
            f"Should I search the whole of {place}, or one city? If one city, which one?"
        )
    if not request.seniority and questions:
        questions.append("What seniority should I target: junior, mid-level or senior?")
    return questions[:3]


def _looks_vague(answer: str) -> bool:
    return answer.strip().lower().strip(".,!") in VAGUE_ANSWERS


def apply_answers(
    request: HiringRequest, questions: list[str], answers: list[str]
) -> tuple[HiringRequest, list[str], list[str]]:
    """Merge answers into the request. Returns (request, assumptions, warnings)."""
    updated = request.model_copy(deep=True)
    assumptions: list[str] = []
    warnings: list[str] = []
    answers = [a.strip() for a in answers] + [""] * max(0, len(questions) - len(answers))

    for question, answer in zip(questions, answers):
        vague = _looks_vague(answer)
        if "Which kind of" in question:
            if vague:
                assumptions.append(
                    f"User gave no clear role type; searched for '{request.role}' as written."
                )
                continue
            lowered = answer.lower()
            if request.role.lower() not in lowered:
                updated.role = f"{answer} {request.role}".replace("  ", " ").strip()
            else:
                updated.role = answer
        elif "whole of" in question:
            if vague:
                assumptions.append(
                    f"User gave no clear area; searched '{request.location}' as a whole region."
                )
                continue
            lowered = answer.lower()
            if any(word in lowered for word in ("whole", "entire", "all of", "state-wide", "statewide")):
                assumptions.append(f"Kept the whole region: {request.location}.")
            else:
                updated.location = answer
        elif "seniority" in question:
            if not vague:
                updated.seniority = answer
            else:
                assumptions.append("Seniority left open; included all levels.")
        else:
            if not vague:
                updated.extra_notes = f"{updated.extra_notes or ''} {answer}".strip()

    if not updated.location.strip():
        updated.location = request.location
        warnings.append("No usable location; searches used the country default.")
    return updated, assumptions, warnings


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------
def intake_node(state: ScoutState) -> dict[str, Any]:
    """Normalise the request, infer currency, and decide if we must ask."""
    request = state["request"]
    request = request.model_copy(deep=True)
    if request.currency in ("", "USD") and _looks_like_non_us(request.location):
        request.currency = infer_currency(request.location)
    questions = detect_ambiguity(request)
    notes = _notes(state)
    if questions:
        notes.questions_asked = questions
    return {
        "request": request,
        "questions": questions,
        "run_notes": notes,
        "stage": "clarify" if questions else "plan",
    }


def _looks_like_non_us(location: str) -> bool:
    return infer_currency(location, default="USD") != "USD"


def clarify_node(state: ScoutState) -> dict[str, Any]:
    """Pause the graph with interrupt(), then merge the user's answers."""
    payload = {
        "questions": state["questions"],
        "role": state["request"].role,
        "location": state["request"].location,
    }
    answers = interrupt(payload)
    if isinstance(answers, dict):
        raw = answers.get("answers") or answers.get("answer") or ""
        answers_list = raw if isinstance(raw, list) else [str(raw)]
    elif isinstance(answers, str):
        answers_list = [answers]
    else:
        answers_list = [str(a) for a in (answers or [])]

    request, assumptions, warnings = apply_answers(
        state["request"], state["questions"], [str(a) for a in answers_list]
    )
    notes = _notes(state)
    notes.answers_given = [str(a) for a in answers_list]
    notes.questions_asked = state["questions"]
    notes.assumptions.extend(assumptions)
    notes.warnings.extend(warnings)
    return {"request": request, "answers": [str(a) for a in answers_list], "run_notes": notes}


def route_after_intake(state: ScoutState) -> str:
    return "clarify" if state.get("questions") else "plan"


def plan_node(state: ScoutState) -> dict[str, Any]:
    """Ask the model for a search plan, with a deterministic fallback."""
    request = state["request"]
    notes = _notes(state)
    plan: SearchPlan | None = None
    try:
        model = get_chat_model().with_structured_output(SearchPlan)
        prompt = prompts.PLAN_PROMPT.format(
            role=request.role,
            location=request.location,
            seniority=request.seniority or "not specified",
            work_mode=request.work_mode,
        )
        plan = invoke_with_retry(
            model,
            [
                SystemMessage(content="You are a careful search planner."),
                HumanMessage(content=prompt),
            ],
        )
    except Exception as exc:  # network, schema drift, quota
        notes.warnings.append(f"Plan model failed ({type(exc).__name__}); used a rule-based plan.")

    if plan is None or not plan.title_variants:
        plan = _fallback_plan(request)
    plan.location = plan.location.strip() or request.location
    # The location text beats the model and the env default: "Bangalore"
    # must search India, not the country set in .env.
    plan.country = (
        infer_country(request.location)
        or infer_country(plan.location)
        or (plan.country or get_settings().adzuna_country)
    ).lower()
    plan.target_postings = max(10, min(plan.target_postings, get_settings().max_postings_hard_limit))
    return {"search_plan": plan, "run_notes": notes, "stage": "review"}


# Plan edits the user may type at the second pause: location=Austin; days_back=60
PLAN_EDIT_KEYS = {
    "title_variants": "title_variants",
    "titles": "title_variants",
    "title": "title_variants",
    "location": "location",
    "where": "location",
    "country": "country",
    "days_back": "days_back",
    "days": "days_back",
    "days_old": "days_back",
    "target_postings": "target_postings",
    "target": "target_postings",
    "count": "target_postings",
}

APPROVE_WORDS = {"", "approve", "approved", "y", "yes", "ok", "okay", "go", "skip", "looks good"}


def _parse_plan_edits(raw: Any) -> dict[str, Any]:
    """Read edits from a dict or from text like "location=Austin; days_back=60"."""
    if isinstance(raw, dict):
        return {str(k).strip().lower(): v for k, v in raw.items()}
    edits: dict[str, Any] = {}
    for part in str(raw or "").replace("\n", ";").split(";"):
        if "=" not in part:
            continue
        key, _, value = part.partition("=")
        edits[key.strip().lower()] = value.strip()
    return edits


def apply_plan_edits(plan: SearchPlan, decision: Any) -> tuple[SearchPlan, list[str], list[str]]:
    """Apply the user's reply at the plan pause.

    Returns the plan, the list of changes and the list of problems.
    An approval, or an empty reply, keeps the plan as it is.
    """
    if decision is None or decision is True:
        return plan, [], []
    if isinstance(decision, str) and decision.strip().lower() in APPROVE_WORDS:
        return plan, [], []
    if isinstance(decision, dict):
        if "edits" in decision:
            raw = decision["edits"]
        elif decision.get("approve"):
            raw = None
        else:
            raw = {k: v for k, v in decision.items() if k != "approve"}
        if not raw:
            return plan, [], []
    else:
        raw = decision

    updated = plan.model_copy(deep=True)
    changes: list[str] = []
    problems: list[str] = []
    settings = get_settings()

    for key, value in _parse_plan_edits(raw).items():
        field = PLAN_EDIT_KEYS.get(key)
        if field is None:
            problems.append(f"Plan edit ignored: unknown field '{key}'.")
            continue
        if field == "title_variants":
            titles = value if isinstance(value, list) else str(value).split(",")
            titles = [str(t).strip() for t in titles if str(t).strip()][:5]
            if not titles:
                problems.append("Plan edit ignored: no job titles were given.")
                continue
            changes.append(f"titles {updated.title_variants} -> {titles}")
            updated.title_variants = titles
        elif field == "location":
            text = str(value).strip()
            if not text:
                problems.append("Plan edit ignored: the location was empty.")
                continue
            changes.append(f"location {updated.location} -> {text}")
            updated.location = text
            updated.country = infer_country(text) or updated.country
        elif field == "country":
            text = str(value).strip().lower()
            if not text:
                problems.append("Plan edit ignored: the country was empty.")
                continue
            changes.append(f"country {updated.country} -> {text}")
            updated.country = text
        elif field == "days_back":
            try:
                days = max(1, min(int(str(value).strip()), 180))
            except ValueError:
                problems.append(f"Plan edit ignored: days_back '{value}' is not a number.")
                continue
            changes.append(f"days_back {updated.days_back} -> {days}")
            updated.days_back = days
        else:  # target_postings
            try:
                target = int(str(value).strip())
            except ValueError:
                problems.append(f"Plan edit ignored: target_postings '{value}' is not a number.")
                continue
            target = max(10, min(target, settings.max_postings_hard_limit))
            changes.append(f"target_postings {updated.target_postings} -> {target}")
            updated.target_postings = target

    return updated, changes, problems


def _fallback_plan(request: HiringRequest) -> SearchPlan:
    role = request.role.strip()
    variants = [role]
    if request.seniority:
        variants.append(f"{request.seniority} {role}".strip())
    variants.append(f"{role} jobs")
    return SearchPlan(
        title_variants=variants[:4],
        location=request.location,
        country=get_settings().adzuna_country,
        days_back=30,
        target_postings=get_settings().target_postings,
        rationale="Rule-based plan: the model was unavailable.",
    )


def review_plan_node(state: ScoutState) -> dict[str, Any]:
    """Second pause: show the search plan, then take an approval or edits."""
    plan = state["search_plan"]
    notes = _notes(state)
    if not state.get("pause_plan", True):
        notes.plan_approved = True
        return {"search_plan": plan, "run_notes": notes, "stage": "fetch"}

    decision = interrupt(
        {
            "plan": plan.model_dump(),
            "note": (
                "Approve the plan, or edit title_variants, location, country, "
                "days_back or target_postings."
            ),
        }
    )
    updated, changes, problems = apply_plan_edits(plan, decision)
    notes.plan_approved = not changes
    notes.plan_edits = changes
    notes.warnings.extend(problems)
    if changes:
        notes.assumptions.append("The user edited the search plan: " + "; ".join(changes))
    return {"search_plan": updated, "run_notes": notes, "stage": "fetch"}


def _fetch_prompt(state: ScoutState, round_index: int) -> str:
    plan = state["search_plan"]
    settings = get_settings()
    have = len(state.get("postings", []))
    return f"""Use the search_jobs tool to gather live job postings.

Plan:
- Title variants: {", ".join(plan.title_variants)}
- Location: {plan.location}
- Country: {plan.country}
- Newer than: {plan.days_back} days
- Target postings: {plan.target_postings}
- Postings already collected: {have}
- Round: {round_index + 1} of {settings.max_broaden_attempts + 1}

Call search_jobs one to four times. Choose the arguments yourself:
- `what` should be a real job title from the variants (not a sentence).
- `where` should be the location, or a wider area if this is a retry round.
- `pages` 1 for a narrow role, 2-3 for a broad one.
Do not explain. Just call the tool."""


def fetch_node(state: ScoutState) -> dict[str, Any]:
    """Let the model choose the tool calls, then execute and dedupe."""
    settings = get_settings()
    plan = state["search_plan"]
    notes = _notes(state)
    round_index = state.get("broaden_count", 0)
    collected: list[RawPosting] = []

    call_specs: list[dict[str, Any]] = []
    try:
        model = get_chat_model().bind_tools([search_jobs])
        response = invoke_with_retry(
            model,
            [
                SystemMessage(content="You are a job-search tool user. Call tools, do not chat."),
                HumanMessage(content=_fetch_prompt(state, round_index)),
            ],
        )
        for call in getattr(response, "tool_calls", []) or []:
            if call.get("name") == "search_jobs":
                call_specs.append(dict(call.get("args") or {}))
    except Exception as exc:
        notes.warnings.append(f"Tool-calling model failed ({type(exc).__name__}); used plan titles directly.")

    if not call_specs:
        call_specs = [
            {"what": title, "where": plan.location, "days_old": plan.days_back, "pages": 1}
            for title in plan.title_variants
        ]

    for spec in call_specs[:4]:
        what = str(spec.get("what") or plan.title_variants[0])
        where = str(spec.get("where") or plan.location)
        try:
            days_old = int(spec.get("days_old") or plan.days_back)
        except (TypeError, ValueError):
            days_old = plan.days_back
        try:
            pages = int(spec.get("pages") or 1)
        except (TypeError, ValueError):
            pages = 1
        try:
            collected.extend(
                fetch_postings(what=what, where=where, days_old=days_old, pages=pages, country=plan.country)
            )
        except JobsAPIError as exc:
            notes.warnings.append(f"Jobs API problem for '{what}' in '{where}': {exc}")

    merged, removed = dedupe(state.get("postings", []) + collected)
    fetched_this_round = len(collected)
    kept_this_round = max(0, len(merged) - len(state.get("postings", [])))
    notes.duplicates_removed += removed
    notes.postings_fetched += fetched_this_round
    notes.broaden_attempts = round_index

    if kept_this_round == 0:
        notes.warnings.append(
            f"Round {round_index + 1} added no new postings for '{plan.location}'."
        )
    return {"postings": merged, "run_notes": notes, "stage": "check_postings"}


def route_after_fetch(state: ScoutState) -> str:
    settings = get_settings()
    enough = len(state.get("postings", [])) >= settings.min_relevant_postings
    attempts = state.get("broaden_count", 0)
    if enough or attempts >= settings.max_broaden_attempts:
        return "analyse"
    return "broaden"


def broaden_node(state: ScoutState) -> dict[str, Any]:
    """Widen the search: more variants, more days, then drop the location."""
    plan = state["search_plan"].model_copy(deep=True)
    attempt = state.get("broaden_count", 0) + 1
    notes = _notes(state)

    if attempt == 1:
        plan.days_back = max(plan.days_back, 60)
        for extra in (f"{plan.title_variants[0].split()[0]} jobs", plan.title_variants[0]):
            if extra not in plan.title_variants:
                plan.title_variants.append(extra)
                break
        notes.warnings.append("Few postings: widened the date range to 60 days and added a broader title.")
    else:
        plan.days_back = max(plan.days_back, 90)
        plan.location = ""
        notes.warnings.append("Still few postings: dropped the location filter and searched 90 days.")

    plan.title_variants = plan.title_variants[:5]
    plan.rationale = (plan.rationale + " Broadened after a thin result set.").strip()
    notes.broaden_attempts = attempt
    return {"search_plan": plan, "broaden_count": attempt, "run_notes": notes, "stage": "fetch"}


def analyse_node(state: ScoutState) -> dict[str, Any]:
    """Compute demand and pay in code; extract skills with the LLM in batches."""
    settings = get_settings()
    notes = _notes(state)
    postings = state.get("postings", [])
    postings, off_topic = _filter_relevant(
        postings, state["request"], state["search_plan"]
    )
    if off_topic:
        notes.assumptions.append(
            f"{off_topic} postings were dropped because their title did not match the role."
        )
    postings, dropped = trim_to_limit(postings, settings.max_postings_hard_limit)
    if dropped:
        notes.assumptions.append(
            f"{dropped} older postings were dropped to stay within the "
            f"{settings.max_postings_hard_limit}-posting analysis limit."
        )

    demand = _compute_demand(postings)
    pay = compute_pay_stats(postings, currency=state["request"].currency)
    if not postings:
        pay = PayStats(currency=state["request"].currency)

    entries: list[PostingSkills] = []
    batches = _chunk(postings, settings.batch_size)
    for index, batch in enumerate(batches):
        if index:
            # Free Gemini tiers limit requests per minute; space the batches.
            time.sleep(3)
        entries.extend(_extract_skills(batch, index, notes))

    known_ids = {p.id for p in postings}
    entries = [e for e in entries if e.posting_id in known_ids]
    top_skills = merge_skill_counts(entries, len(postings))

    if not postings:
        notes.warnings.append("No postings were found, so the brief is based on no market data.")
    return {
        "postings": postings,
        "demand": demand,
        "pay": pay,
        "top_skills": top_skills,
        "run_notes": notes,
        "stage": "write_brief",
    }


ROLE_STOPWORDS = {
    "the", "and", "for", "job", "jobs", "mid", "level", "senior", "junior",
    "lead", "staff", "principal", "head", "vice", "president", "all", "any",
}


def _title_tokens(text: str) -> set[str]:
    import re

    return {
        word
        for word in re.findall(r"[a-z0-9+#]+", text.lower())
        if len(word) >= 3 and word not in ROLE_STOPWORDS
    }


def _filter_relevant(
    postings: list[RawPosting], request: HiringRequest, plan: SearchPlan
) -> tuple[list[RawPosting], int]:
    """Drop postings whose title shares no word with the role we searched for.

    Adzuna keyword search is loose: "Software Engineer" in Austin also
    returns support and hardware roles. Title overlap is a cheap, explainable
    filter.
    """
    wanted = _title_tokens(" ".join([request.role, *plan.title_variants]))
    if not wanted:
        return postings, 0
    kept = [p for p in postings if _title_tokens(p.title) & wanted]
    return kept, len(postings) - len(kept)


def _chunk(items: list[RawPosting], size: int) -> list[list[RawPosting]]:
    size = max(1, size)
    return [items[i : i + size] for i in range(0, len(items), size)]


def _compute_demand(postings: list[RawPosting]) -> DemandStats:
    ages = [p.age_days for p in postings if p.age_days is not None]
    employers: dict[str, int] = {}
    for posting in postings:
        name = posting.company.strip()
        if name and name.lower() not in ("unknown", "n/a"):
            employers[name] = employers.get(name, 0) + 1
    top = sorted(employers.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    return DemandStats(
        postings_analysed=len(postings),
        median_age_days=round(sorted(ages)[len(ages) // 2], 1) if ages else None,
        top_employers=[EmployerCount(employer=k, count=v) for k, v in top],
    )


def _postings_block(batch: list[RawPosting]) -> str:
    lines = []
    for posting in batch:
        description = " ".join(posting.description.split())[:1200]
        lines.append(f"id={posting.id} | {posting.title} @ {posting.company}\n{description}")
    return "\n\n".join(lines)


def _extract_skills(batch: list[RawPosting], index: int, notes: RunNotes) -> list[PostingSkills]:
    """One batch of postings -> per-posting skills. Retries once, then a fallback model."""
    prompt = prompts.SKILL_EXTRACTION_PROMPT.format(postings_block=_postings_block(batch))
    fallback_used = False
    for attempt in range(2):
        try:
            model = get_chat_model(fallback=(attempt == 1))
            fallback_used = attempt == 1
            extractor = model.with_structured_output(SkillExtraction)
            result = invoke_with_retry(
                extractor,
                [
                    SystemMessage(content="You extract skills from job postings. Be literal."),
                    HumanMessage(content=prompt),
                ],
            )
            if result and result.postings:
                return result.postings
            notes.warnings.append(f"Batch {index + 1}: the model returned no skills; retried.")
        except Exception as exc:
            notes.warnings.append(
                f"Batch {index + 1} skill extraction failed ({type(exc).__name__}); retried."
            )
            if "RateLimit" in type(exc).__name__:
                time.sleep(15)
    if fallback_used:
        notes.assumptions.append(f"Batch {index + 1} used the fallback model.")
    else:
        notes.assumptions.append(
            f"Batch {index + 1} skills could not be extracted; keyword matching used instead."
        )
    return _keyword_skill_fallback(batch)


_SKILL_PATTERNS: list[tuple[str, Any]] | None = None


def _skill_patterns() -> list[tuple[str, Any]]:
    """Whole-word matchers per skill, so "r" does not match every posting."""
    global _SKILL_PATTERNS
    if _SKILL_PATTERNS is None:
        import re

        from talent_scout.skills import SKILL_ALIASES

        patterns: list[tuple[str, Any]] = []
        seen: set[str] = set()
        for canonical, aliases in SKILL_ALIASES.items():
            for term in (canonical.lower(), *aliases):
                term = term.strip().lower()
                if not term or term in seen:
                    continue
                # One- and two-letter terms (r, ts, js, ml) are too noisy.
                if len(term) < 3 and term not in ("c++", "c#"):
                    continue
                seen.add(term)
                patterns.append(
                    (
                        canonical,
                        re.compile(
                            rf"(?<![\w+#.]){re.escape(term)}(?![\w+#])", re.IGNORECASE
                        ),
                    )
                )
        _SKILL_PATTERNS = patterns
    return _SKILL_PATTERNS


def _keyword_skill_fallback(batch: list[RawPosting]) -> list[PostingSkills]:
    """Used only when the model cannot extract skills."""
    patterns = _skill_patterns()
    found: list[PostingSkills] = []
    for posting in batch:
        text = f"{posting.title} {posting.description}"
        skills = [canonical for canonical, pattern in patterns if pattern.search(text)]
        found.append(PostingSkills(posting_id=posting.id, skills=skills))
    return found


def _brief_facts(state: ScoutState) -> dict[str, str]:
    request = state["request"]
    demand = state.get("demand") or DemandStats()
    pay = state.get("pay") or PayStats(currency=request.currency)
    skills = state.get("top_skills", [])
    notes = state.get("run_notes") or _new_notes()
    plan = state["search_plan"]

    employers = ", ".join(f"{e.employer} ({e.count})" for e in demand.top_employers) or "not available"
    skill_text = ", ".join(f"{s.skill} ({s.count})" for s in skills[:10]) or "not available"
    caveats = "; ".join([*notes.warnings, *notes.assumptions]) or "none"

    return {
        "role": request.role,
        "location": request.location or plan.location or "the country",
        "seniority": request.seniority or "not specified",
        "work_mode": request.work_mode,
        "analysed": str(demand.postings_analysed),
        "fetched": str(notes.postings_fetched),
        "dupes": str(notes.duplicates_removed),
        "broades": str(notes.broaden_attempts),
        "currency": pay.currency,
        "median": format_money(pay.median, pay.currency),
        "p25": format_money(pay.p25, pay.currency),
        "p75": format_money(pay.p75, pay.currency),
        "disclosure": f"{pay.disclosure_share:.0%}",
        "pay_note": (
            f"pay disclosed in {pay.disclosed_count} of {demand.postings_analysed} postings"
            + ("; too thin to quote a reliable median" if pay.disclosed_count < 10 else "")
        ),
        "median_age": str(demand.median_age_days if demand.median_age_days is not None else "unknown"),
        "employers": employers,
        "skills": skill_text,
        "titles": ", ".join(plan.title_variants),
        "caveats": caveats,
    }


def write_brief_node(state: ScoutState) -> dict[str, Any]:
    """Turn the computed facts into the final MarketBrief."""
    notes = _notes(state)
    facts = _brief_facts(state)
    narrative: BriefNarrative | None = None

    for attempt in range(2):
        try:
            model = get_chat_model(fallback=(attempt == 1)).with_structured_output(BriefNarrative)
            narrative = invoke_with_retry(
                model,
                [
                    SystemMessage(
                        content="You write hiring market briefs. Every number must come from the facts."
                    ),
                    HumanMessage(content=prompts.BRIEF_PROMPT.format(**facts)),
                ],
            )
            if narrative and narrative.insights:
                if attempt == 1:
                    notes.assumptions.append(
                        "The brief used the fallback model after the first attempt failed."
                    )
                break
        except Exception as exc:
            notes.warnings.append(f"Brief model attempt {attempt + 1} failed ({type(exc).__name__}).")

    if narrative is None:
        narrative = _fallback_narrative(state, facts)
        notes.assumptions.append("The brief text was written by rules because the model output was unusable.")

    pay = state.get("pay") or PayStats(currency=state["request"].currency)
    demand = state.get("demand") or DemandStats()
    skills = state.get("top_skills", [])
    narrative = _sanitise_narrative(narrative, demand.postings_analysed, skills, pay)

    notes.postings_analysed = demand.postings_analysed
    brief = MarketBrief(
        request=state["request"],
        search_plan=state["search_plan"],
        summary=narrative.summary,
        demand=demand,
        pay=pay,
        top_skills=skills[:12],
        insights=narrative.insights,
        recommendations=narrative.recommendations,
        outlook=narrative.outlook,
        run_notes=notes,
    )
    return {"brief": brief, "run_notes": notes, "stage": "done"}


def _sanitise_narrative(
    narrative: BriefNarrative, analysed: int, skills: list[SkillCount], pay: PayStats
) -> BriefNarrative:
    """Keep the model honest: clamp evidence counts and fix empty skills."""
    cleaned: list[Insight] = []
    for insight in narrative.insights[:6]:
        count = max(0, min(insight.evidence_count, analysed))
        caveat = insight.caveat
        if insight.confidence in (Confidence.medium, Confidence.low) and not caveat:
            caveat = "Evidence is thin or mixed; treat this as a direction, not a fact."
        cleaned.append(insight.model_copy(update={"evidence_count": count, "caveat": caveat}))
    if not cleaned:
        cleaned = [
            Insight(
                text=f"Only {analysed} postings were available; findings are directional.",
                confidence=Confidence.low,
                evidence_count=analysed,
                caveat="Small sample.",
            )
        ]

    rec = narrative.recommendations
    if not rec.top_skills:
        rec = rec.model_copy(update={"top_skills": [s.skill for s in skills[:5]] or ["Not enough data"]})
    if pay.disclosed_count < 10:
        # Do not dress up a median built from a handful of postings.
        thin = f"Not enough disclosed pay ({pay.disclosed_count} postings)"
        rec = rec.model_copy(update={"salary_band": thin})
    elif not rec.salary_band:
        band = f"{pay.currency} {format_money(pay.p25, pay.currency)}-{format_money(pay.p75, pay.currency)}"
        rec = rec.model_copy(update={"salary_band": band})
    return narrative.model_copy(update={"insights": cleaned, "recommendations": rec})


def _fallback_narrative(state: ScoutState, facts: dict[str, str]) -> BriefNarrative:
    demand = state.get("demand") or DemandStats()
    pay = state.get("pay") or PayStats(currency=state["request"].currency)
    skills = state.get("top_skills", [])
    analysed = demand.postings_analysed
    confidence = Confidence.high if analysed >= 25 else Confidence.medium if analysed >= 10 else Confidence.low

    pay_text = (
        f"Median advertised pay is {facts['median']} a year (middle 50%: {facts['p25']} to {facts['p75']})."
        if pay.median and pay.disclosed_count >= 10
        else f"Only {pay.disclosed_count} of {analysed} postings disclose pay, so the brief does not quote a salary band."
        if pay.median
        else "Too few postings disclose pay to set a reliable salary band."
    )
    summary = (
        f"We found {analysed} relevant postings for {facts['role']} in {facts['location']}. "
        f"{pay_text} "
        f"The market looks {_rule_outlook(demand, pay, skills).outlook.value.lower()}."
    )
    top = ", ".join(s.skill for s in skills[:5]) or "no clear skill pattern"
    return BriefNarrative(
        summary=summary,
        insights=[
            Insight(
                text=f"{analysed} relevant postings were live in the search window.",
                confidence=confidence,
                evidence_count=analysed,
                caveat=None if confidence is Confidence.high else "Small sample; verify before sharing.",
            ),
            Insight(
                text=f"{pay.disclosure_share:.0%} of postings disclose pay; the middle 50% is {facts['p25']} to {facts['p75']}.",
                confidence=confidence if pay.disclosed_count >= 10 else Confidence.low,
                evidence_count=pay.disclosed_count,
                caveat=None if pay.disclosed_count >= 10 else "Pay data is sparse.",
            ),
            Insight(
                text=f"Most requested skills: {top}.",
                confidence=confidence,
                evidence_count=analysed,
                caveat=None if analysed >= 25 else "Skill counts come from a small sample.",
            ),
        ],
        recommendations=Recommendation(
            job_title=facts["role"],
            salary_band=f"{pay.currency} {facts['p25']}-{facts['p75']}",
            top_skills=[s.skill for s in skills[:6]] or ["Not enough data"],
        ),
        outlook=_rule_outlook(demand, pay, skills),
    )


def _rule_outlook(demand: DemandStats, pay: PayStats, skills: list[SkillCount]) -> OutlookVerdict:
    """Rule-based outlook, used as the fallback and as a sanity check."""
    count = demand.postings_analysed
    concentrated = bool(skills) and skills[0].share >= 0.6
    few = count < 10
    if few:
        return OutlookVerdict(
            outlook=Outlook.hard_to_fill,
            reason=f"Only {count} relevant postings were found, so talent is scarce or the role is narrow.",
        )
    if concentrated and pay.disclosure_share < 0.35:
        return OutlookVerdict(
            outlook=Outlook.competitive,
            reason=(
                f"{count} postings compete on a narrow skill set ({skills[0].skill} in "
                f"{skills[0].share:.0%}) with little pay transparency."
            ),
        )
    if count >= 80:
        return OutlookVerdict(
            outlook=Outlook.favourable,
            reason=f"{count} live postings give candidates choice, so standard pay and a clear ad should compete.",
        )
    return OutlookVerdict(
        outlook=Outlook.competitive,
        reason=f"{count} postings from several employers mean pay and ad quality decide the outcome.",
    )


# --------------------------------------------------------------------------
# Graph
# --------------------------------------------------------------------------
def _default_checkpointer() -> MemorySaver:
    """In-memory checkpointer that accepts our Pydantic models."""
    try:
        from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

        serde = JsonPlusSerializer(
            allowed_msgpack_modules=[
                ("talent_scout.models", "HiringRequest"),
                ("talent_scout.models", "SearchPlan"),
                ("talent_scout.models", "RawPosting"),
                ("talent_scout.models", "MarketBrief"),
                ("talent_scout.models", "RunNotes"),
                ("talent_scout.models", "PostingSkills"),
                ("talent_scout.models", "DemandStats"),
                ("talent_scout.models", "PayStats"),
                ("talent_scout.models", "SkillCount"),
                ("talent_scout.models", "EmployerCount"),
                ("talent_scout.models", "Insight"),
                ("talent_scout.models", "Recommendation"),
                ("talent_scout.models", "OutlookVerdict"),
                ("talent_scout.models", "BatchSummary"),
            ]
        )
        return MemorySaver(serde=serde)
    except Exception:  # older langgraph without this option
        return MemorySaver()


def build_graph(checkpointer: MemorySaver | None = None):
    """Build and compile the graph. MemorySaver lets a paused run resume."""
    graph = StateGraph(ScoutState)
    graph.add_node("intake", intake_node)
    graph.add_node("clarify", clarify_node)
    graph.add_node("plan", plan_node)
    graph.add_node("review_plan", review_plan_node)
    graph.add_node("fetch", fetch_node)
    graph.add_node("broaden", broaden_node)
    graph.add_node("analyse", analyse_node)
    graph.add_node("write_brief", write_brief_node)

    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake", route_after_intake, {"clarify": "clarify", "plan": "plan"}
    )
    graph.add_edge("clarify", "plan")
    graph.add_edge("plan", "review_plan")
    graph.add_edge("review_plan", "fetch")
    graph.add_conditional_edges(
        "fetch", route_after_fetch, {"broaden": "broaden", "analyse": "analyse"}
    )
    graph.add_edge("broaden", "fetch")
    graph.add_edge("analyse", "write_brief")
    graph.add_edge("write_brief", END)

    return graph.compile(checkpointer=checkpointer or _default_checkpointer())


def resume_with_answers(graph, thread_id: str, answers: list[str]):
    """Resume a paused run on the same thread."""
    config = {"configurable": {"thread_id": thread_id}}
    return graph.invoke(Command(resume=answers), config=config)
