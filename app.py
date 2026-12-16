"""Web UI for the Talent Market Scout Agent.

Run it with:
    PYTHONPATH=src streamlit run app.py
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from langgraph.types import Command

# Streamlit Community Cloud does not set PYTHONPATH, so add src/ here.
_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def _load_cloud_secrets() -> None:
    """Copy the app secrets into the environment, so the config can read them.

    This runs on every rerun. A key edited in the cloud dashboard replaces the old
    value straight away. A local .env is loaded by config.py and left alone.
    """
    global SECRET_KEY_NAMES
    names: list[str] = []

    def _walk(items: Any) -> None:
        for key, value in items:
            # Plain numbers in the secrets box arrive as int or float; keep them as text.
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                text = str(value).strip().strip('"').strip("'")
                if text:
                    name = str(key).strip().upper()
                    os.environ[name] = text
                    names.append(name)
            elif hasattr(value, "items"):
                # Keys inside a [section] table still count.
                _walk(value.items())

    try:
        _walk(st.secrets.items())
    except Exception:  # noqa: BLE001 - no secrets file locally is normal
        pass
    if names or "SECRET_KEY_NAMES" not in globals():
        SECRET_KEY_NAMES = sorted(set(names))


SECRET_KEY_NAMES: list[str] = []
_load_cloud_secrets()

from talent_scout.config import get_settings  # noqa: E402
from talent_scout.graph import build_graph  # noqa: E402
from talent_scout.models import HiringRequest  # noqa: E402


# Bump this string when the graph or model code changes. A browser session that is still
# open from the older code then drops its paused run instead of resuming stale objects.
APP_BUILD = "2026-12-15a"

STALE_MESSAGE = (
    "The app was updated while a run was paused, so the saved run no longer fits. "
    "Press Start search again to run it with the current code."
)


def _failure_message(exc: Exception) -> str:
    if type(exc).__name__ == "ValidationError":
        return (
            "The saved run state does not fit the current code. "
            "Press Start search again to start a fresh run."
        )
    message = f"The run failed: {exc}"
    if "ADZUNA_APP_ID" in str(exc):
        seen = ", ".join(SECRET_KEY_NAMES) if SECRET_KEY_NAMES else "none"
        message += (
            f"\n\nSecret keys that reached the app: {seen}. "
            "The app reads st.secrets on each rerun, so a saved change needs no reboot. "
            "Check the key names and that each value sits on its own line."
        )
    return message


def _ensure_graph() -> None:
    """Keep one graph per browser session, and rebuild it when the app code changed."""
    if st.session_state.get("app_build") != APP_BUILD:
        had_run = bool(st.session_state.get("thread_id"))
        st.session_state.clear()
        st.session_state.app_build = APP_BUILD
        st.session_state.graph = build_graph()
        if had_run:
            st.session_state.error = STALE_MESSAGE
        return
    if "graph" not in st.session_state:
        st.session_state.graph = build_graph()


def get_graph():
    _ensure_graph()
    return st.session_state.graph


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _remember(result: dict[str, Any]) -> None:
    """Save the paused payload, or the finished brief, into the browser session."""
    if "__interrupt__" in result:
        pauses = result.get("__interrupt__") or []
        st.session_state.pending = pauses[0].value if pauses else {}
        return
    brief = result.get("brief")
    st.session_state.pending = None
    if brief is None:
        st.session_state.error = "No brief was produced. See the run notes below."
        notes = result.get("run_notes")
        st.session_state.notes = notes.model_dump() if notes else {}
        return
    st.session_state.brief_json = brief.model_dump_json(indent=2)
    st.session_state.brief_md = brief.to_markdown()
    notes = result.get("run_notes")
    st.session_state.notes = notes.model_dump() if notes else {}
    _remember_tables(result)


def _remember_tables(result: dict[str, Any]) -> None:
    """Keep the analysed postings and the summary tables for the page."""
    postings = result.get("postings") or []
    skill_entries = result.get("skill_entries") or []
    skills_by_posting = {
        getattr(entry, "posting_id", None): getattr(entry, "skills", []) for entry in skill_entries
    }
    rows = []
    for posting in postings:
        created = getattr(posting, "created", None)
        rows.append(
            {
                "Title": posting.title,
                "Company": posting.company,
                "Location": posting.location,
                "Posted": created.date().isoformat() if created else "",
                "Age (days)": posting.age_days,
                "Pay min (as posted)": posting.salary_min,
                "Pay max (as posted)": posting.salary_max,
                "Skills": ", ".join(skills_by_posting.get(posting.id, [])),
                "Link": posting.redirect_url,
            }
        )
    st.session_state.postings = rows
    st.session_state.top_skills = [
        {"Skill": s.skill, "Postings": s.count, "Share": f"{s.share:.0%}"}
        for s in (result.get("top_skills") or [])
    ]
    demand = result.get("demand")
    st.session_state.employers = [
        {"Employer": e.employer, "Postings": e.count}
        for e in (getattr(demand, "top_employers", None) or [])
    ]


def _resume(reply: Any) -> None:
    graph = get_graph()
    result = graph.invoke(Command(resume=reply), config=_config(st.session_state.thread_id))
    _remember(result)


def _reset() -> None:
    for key in (
        "thread_id", "pending", "brief_json", "brief_md", "notes", "error",
        "postings", "top_skills", "employers",
    ):
        st.session_state.pop(key, None)


def start_search(role: str, location: str, seniority: str, work_mode: str, currency: str) -> None:
    _reset()
    thread_id = f"web-{uuid.uuid4().hex[:8]}"
    st.session_state.thread_id = thread_id
    request = HiringRequest(
        role=role.strip(),
        location=location.strip(),
        seniority=seniority.strip() or None,
        work_mode=work_mode,  # type: ignore[arg-type]
        currency=currency.strip().upper() or "USD",
    )
    try:
        with st.spinner("Reading the request and planning the search..."):
            result = get_graph().invoke(
                {"request": request, "pause_plan": True}, config=_config(thread_id)
            )
        _remember(result)
    except Exception as exc:  # noqa: BLE001 - show the cause to the user
        st.session_state.error = _failure_message(exc)


def render_questions(payload: dict[str, Any]) -> None:
    questions = payload.get("questions") or []
    st.subheader("The agent needs a little more detail")
    st.write("Your answers change the search. A vague answer becomes a written assumption.")
    with st.form("questions_form"):
        answers = [
            st.text_input(f"{index}. {question}", key=f"q_{st.session_state.thread_id}_{index}")
            for index, question in enumerate(questions, start=1)
        ]
        clicked = st.form_submit_button("Send answers", type="primary")
    if clicked:
        try:
            with st.spinner("Updating the request and planning the search..."):
                _resume(answers)
        except Exception as exc:  # noqa: BLE001
            st.session_state.error = _failure_message(exc)
        st.rerun()


def render_plan(payload: dict[str, Any]) -> None:
    plan = payload.get("plan") or {}
    st.subheader("Review the search plan")
    st.write("Approve the plan, or change it before the agent fetches postings.")

    col1, col2 = st.columns(2)
    col1.metric("Location", str(plan.get("location", "-")))
    col2.metric("Country code", str(plan.get("country", "-")).upper())
    if plan.get("rationale"):
        st.caption(f"Why: {plan['rationale']}")

    old_titles = ", ".join(plan.get("title_variants") or [])
    old_location = str(plan.get("location", ""))
    old_days = int(plan.get("days_back") or 30)
    old_target = int(plan.get("target_postings") or 40)
    hard_limit = max(get_settings().max_postings_hard_limit, old_target)

    with st.form("plan_form"):
        titles = st.text_input("Job titles to search (comma separated)", value=old_titles)
        location = st.text_input("Location", value=old_location)
        c1, c2 = st.columns(2)
        days_back = c1.number_input("Newer than (days)", min_value=1, max_value=180, value=old_days)
        target_postings = c2.number_input(
            "Target postings", min_value=10, max_value=hard_limit, value=old_target
        )
        b1, b2 = st.columns(2)
        approve = b1.form_submit_button("Approve and fetch", type="primary")
        apply_edits = b2.form_submit_button("Apply changes and fetch")

    if approve or apply_edits:
        edits: list[str] = []
        if apply_edits:
            if titles.strip() != old_titles:
                edits.append(f"titles={titles.strip()}")
            if location.strip() != old_location:
                edits.append(f"location={location.strip()}")
            if int(days_back) != old_days:
                edits.append(f"days_back={int(days_back)}")
            if int(target_postings) != old_target:
                edits.append(f"target_postings={int(target_postings)}")
        reply: dict[str, Any] = {"edits": "; ".join(edits)} if edits else {"approve": True}
        try:
            with st.spinner("Fetching postings and writing the brief. This can take a minute..."):
                _resume(reply)
        except Exception as exc:  # noqa: BLE001
            st.session_state.error = _failure_message(exc)
            st.session_state.pending = None
        st.rerun()


def render_brief() -> None:
    st.markdown(st.session_state.brief_md)
    st.divider()

    rows = st.session_state.get("postings") or []
    st.subheader(f"Postings retrieved and analysed ({len(rows)})")
    if rows:
        frame = pd.DataFrame(rows)
        has_pay = frame["Pay min (as posted)"].notna().any() or frame["Pay max (as posted)"].notna().any()
        columns = [
            c for c in frame.columns if has_pay or c not in ("Pay min (as posted)", "Pay max (as posted)")
        ]
        st.dataframe(
            frame[columns],
            hide_index=True,
            width="stretch",
            column_config={
                "Link": st.column_config.LinkColumn("Posting", display_text="Open"),
            },
        )
        if has_pay:
            st.caption(
                "Pay columns show the figures as the jobs API posted them, in the request currency. "
                "Hourly figures are not converted in this table."
            )
    else:
        st.write("No postings were retrieved.")

    left, right = st.columns(2)
    with left:
        st.markdown("**Most requested skills**")
        skills = st.session_state.get("top_skills") or []
        if skills:
            st.dataframe(pd.DataFrame(skills), hide_index=True, width="stretch")
        else:
            st.write("No skills found.")
    with right:
        st.markdown("**Top hiring employers**")
        employers = st.session_state.get("employers") or []
        if employers:
            st.dataframe(pd.DataFrame(employers), hide_index=True, width="stretch")
        else:
            st.write("No employers found.")
    st.divider()
    col1, col2 = st.columns(2)
    col1.download_button(
        "Download JSON",
        data=st.session_state.brief_json,
        file_name=f"{st.session_state.thread_id}.json",
        mime="application/json",
        width="stretch",
    )
    col2.download_button(
        "Download Markdown",
        data=st.session_state.brief_md,
        file_name=f"{st.session_state.thread_id}.md",
        mime="text/markdown",
        width="stretch",
    )
    notes = st.session_state.get("notes") or {}
    if notes:
        with st.expander("Run notes (JSON)"):
            st.json(notes)


def main() -> None:
    st.set_page_config(page_title="Talent Market Scout", page_icon=":mag:", layout="centered")
    get_settings.cache_clear()
    _ensure_graph()
    st.title("Talent Market Scout")
    st.caption(
        "Live job postings become a short talent market brief. "
        "The agent pauses to ask about vague requests, and pauses again to show its search plan."
    )

    with st.sidebar:
        st.header("New search")
        with st.form("request_form"):
            role = st.text_input("Role", placeholder="Data Analyst")
            location = st.text_input("Location", placeholder="Bangalore")
            seniority = st.text_input("Seniority (optional)", placeholder="mid-level")
            work_mode = st.selectbox("Work mode", ["any", "remote", "hybrid", "onsite"])
            currency = st.selectbox("Currency", ["USD", "INR", "GBP", "EUR", "CAD", "AUD"])
            submitted = st.form_submit_button("Start search", type="primary")
        if submitted:
            if not role.strip() or not location.strip():
                st.warning("Enter a role and a location.")
            else:
                start_search(role, location, seniority, work_mode, currency)
                st.rerun()
        st.divider()
        st.caption("Try a vague request such as 'Engineer' in 'Texas' to see the question pause.")
        if st.session_state.get("thread_id"):
            st.caption(f"Run id: {st.session_state.thread_id}")

    error = st.session_state.get("error")
    if error:
        st.error(error)

    pending = st.session_state.get("pending")
    if pending is not None:
        if "plan" in pending:
            render_plan(pending)
        else:
            render_questions(pending)
        return

    if st.session_state.get("brief_json"):
        render_brief()
        return

    if not st.session_state.get("thread_id"):
        st.info("Fill the form in the sidebar and press **Start search**.")


main()
