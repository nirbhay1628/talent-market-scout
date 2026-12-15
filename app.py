"""Web UI for the Talent Market Scout Agent.

Run it with:
    PYTHONPATH=src streamlit run app.py
"""

from __future__ import annotations

import uuid
from typing import Any

import streamlit as st
from langgraph.types import Command

from talent_scout.config import get_settings
from talent_scout.graph import build_graph
from talent_scout.models import HiringRequest


@st.cache_resource
def get_graph():
    """One compiled graph per server. The memory checkpointer keeps paused runs here."""
    return build_graph()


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


def _resume(reply: Any) -> None:
    graph = get_graph()
    result = graph.invoke(Command(resume=reply), config=_config(st.session_state.thread_id))
    _remember(result)


def _reset() -> None:
    for key in ("thread_id", "pending", "brief_json", "brief_md", "notes", "error"):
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
        st.session_state.error = f"The run failed: {exc}"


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
            st.session_state.error = f"The run failed: {exc}"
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
            st.session_state.error = f"The run failed: {exc}"
        st.rerun()


def render_brief() -> None:
    st.markdown(st.session_state.brief_md)
    st.divider()
    col1, col2 = st.columns(2)
    col1.download_button(
        "Download JSON",
        data=st.session_state.brief_json,
        file_name=f"{st.session_state.thread_id}.json",
        mime="application/json",
        use_container_width=True,
    )
    col2.download_button(
        "Download Markdown",
        data=st.session_state.brief_md,
        file_name=f"{st.session_state.thread_id}.md",
        mime="text/markdown",
        use_container_width=True,
    )
    notes = st.session_state.get("notes") or {}
    if notes:
        with st.expander("Run notes (JSON)"):
            st.json(notes)


def main() -> None:
    st.set_page_config(page_title="Talent Market Scout", page_icon=":mag:", layout="centered")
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
