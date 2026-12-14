# Talent Market Scout Agent — Design Write-up

**Repo:** https://github.com/nirbhay1628/talent-market-scout

Covers architecture, human-in-the-loop, failure modes and what's next.

## The problem

A recruiter needs four answers for one role in one place: how many employers hire now, what pay looks like, which skills repeat, and whether the role is easy or hard to fill.

A chatbot answers from memory, so the answer looks the same whether the market is real or invented, and a vague request like "Engineer, Texas" becomes a confident paragraph instead of a question. This agent asks for the missing detail first, then answers with numbers taken from live job postings. When the evidence is thin, it says so.

## Architecture

```
START -> intake -> (questions?) --yes--> clarify [interrupt] --> plan
                            \--no-------------------------------> plan
plan -> review_plan [interrupt] -> fetch -> (enough postings?) --no, tries < 2--> broaden --> fetch
                                                     \--yes or out of tries--------> analyse
analyse -> write_brief -> END
```

A typed `StateGraph` with eight nodes and two conditional edges: one after `intake` (ask, or plan), one after `fetch` (broaden, or analyse). One state object carries the request, the plan, the postings, the statistics and the notes; the posting list and the batch list use additive reducers.

| Node | Job |
|---|---|
| `intake` | Normalises the request and picks a currency from the place name, so a Bangalore search does not report dollars. |
| `clarify` | Asks up to three questions, then pauses. |
| `plan` | Asks the model for title variants, a date window and a target count. |
| `review_plan` | Second pause: shows the plan and takes an approval or edits. |
| `fetch` | The model calls `search_jobs`, an Adzuna search wrapped as a LangChain `@tool`. The model picks the words and pages; the code de-duplicates. |
| `broaden` | Widens the search: more days and one more title, then no location filter. |
| `analyse` | Computes demand and pay in Python; extracts skills with the model in batches. |
| `write_brief` | Writes the narrative and returns a Pydantic `MarketBrief`. |

The model does the work that needs language: the search plan, the tool arguments, the skill names and the prose. The code does the arithmetic.

## Human-in-the-loop

`clarify` calls `interrupt()` with up to three questions. The graph stops, and a `MemorySaver` checkpointer holds the state under the thread id. The caller resumes with `Command(resume=[...])`, and the node continues from that line, not from the start.

This saves cost and keeps the brief honest. A wrong guess wastes model calls and API quota; one short question costs almost nothing. Answers merge by rule: "software engineer" becomes the role, "Austin" the location, "mid-level" the seniority. A vague answer like "any" does not stop the run. It becomes a written assumption, so the reader sees what was guessed. The CLI loops until no interrupt remains, and `--answer` makes a paused run reproducible.

The second pause sits before the search. `review_plan` shows the titles, the location, the date window and the target count, then waits. The user approves, or types an edit such as `location=Austin; days_back=60; target_postings=80`. Edits are checked against the same limits as the model's plan, an unknown field is reported and ignored, and the change is written into the run notes. `--plan-edit` sends edits on the command line, and `--no-plan-review` skips this pause.

## Keeping the numbers honest

The model writes words; the code writes numbers. Posting count, median age, top employers, pay median, middle 50%, disclosure share and skill counts all come from Python over the real postings. Three guards sit on top:

1. **Skills count once per posting.** A word repeated five times in one ad counts once, and aliases merge first (Postgres and PostgreSQL are one skill).
2. **The narrative is checked after it is written.** `_sanitise_narrative` clamps each insight's evidence count to the postings analysed and adds a caveat to any medium or low confidence claim without one.
3. **Thin pay is not dressed up.** Under 10 disclosed salaries the band becomes "Not enough disclosed pay", whatever the model wrote. In the Bangalore run only 2 of 67 postings gave a figure, so the brief quotes no band instead of a median built from two ads.

Every fallback goes into the run notes: which batch failed, which model ran, how many postings were dropped, what was assumed.

## Why the thresholds sit where they do

| Rule | Value | Reason |
|---|---|---|
| Minimum relevant postings | 10 | Below 10, one unusual ad moves the median and flips the skill list. |
| Broaden attempts | 2 | One retry covers a narrow search; a third mostly repeats the same ads and burns quota. |
| Target postings | 40 | Enough for a stable top-five skill list, small enough for a free key and a short run. |
| Batch size | 50 | Small enough that the model returns every posting id, with predictable token cost. |
| Hard limit | 200 | Adzuna stops at 200 per query, so the cap keeps a run short and bounded. |
| High confidence | 25+ postings | Near 25 the median stops jumping between runs; under it the middle 50% moves by thousands. |
| Medium confidence | 10–24 | Enough to state a direction, not enough to promise a number, so the insight gets a caveat. |
| Low confidence | under 10 | This describes a few ads, not a market. Few ads also means a narrow role, so the outlook becomes "Hard to fill". |
| Thin pay | under 10 disclosed | The disclosure share is itself a finding, and a median from fewer than 10 figures is noise. |
| Favourable outlook | 80+ postings | At this size candidates have real choice, so pay and ad quality decide the outcome. |

These are heuristics, not market facts. They live in `PLAN.md` and in code, so a reviewer can change one and watch the effect.

## Failure modes

Each failure has a planned response, and the brief reports it:

| What can go wrong | What the agent does |
|---|---|
| Vague request or vague answer | Asks up to three questions; vague answers become written assumptions. |
| Too few postings | Widens the search twice (days and titles, then no location), then reports the thin sample and lowers confidence. |
| Off-topic ads | Drops ads whose title shares no word with the role, and writes the dropped count into the notes. |
| Model rate limit or timeout | Retries with backoff, then switches to the fallback model; the notes name the model that ran. |
| A skill batch fails | Retries the batch, then falls back to a whole-word keyword matcher and says so. |
| Thin or missing pay | Quotes no band below 10 disclosed salaries and reports the disclosure share. |
| A careless narrative | `_sanitise_narrative` clamps evidence counts and adds caveats after the model writes. |

What is left:

- **Short descriptions.** Adzuna cuts ad text near 500 characters, so skill counts are lower than full text would give and pay written mid-ad is often lost.
- **Sparse, uneven pay data.** Disclosure varies by country and employer. The brief reports the share instead of hiding it.
- **One source.** Adzuna only, so a thin result may mean a thin market or a thin data source, and the agent cannot tell them apart.
- **Title-word filter.** It also drops real ads whose title uses an unexpected word.
- **One currency, one period.** Hourly pay converts at 2080 hours a year; cross-currency comparison is out of scope.
- **Free-tier limits.** Gemini's free tier allows few requests a day, so a long day of runs can still hit the cap.
- **In-memory state, no web UI.** A paused run lives inside one process, and the agent runs from the terminal.

## What the live runs showed

- **Data Analyst, Bangalore.** 67 relevant postings, no questions; the plan was approved at the second pause. 2 disclosed pay, so no band. Top skills: ETL 11, Data Analytics 8, Data Modelling 8, Python 5, SQL 5. Outlook: Hard to fill.
- **Engineer, Texas.** Paused with three questions; answers were software engineer, Austin, mid-level. The plan was approved at the second pause. 72 postings, 71 disclose pay, median $161k, middle 50% $126k–$196k. Top employers: Amazon 8, Oracle 8, Deloitte 5. Outlook: Competitive.

Both briefs are in `samples/`.

## What's next

1. A small Streamlit page over the same graph, so the questions and the plan appear as a form.
2. The `Send` API for parallel batches, to cut the wall time of a 200-posting run.
3. A `Store` for long-term memory, so a repeated market keeps its history.
4. A second data source, so a thin Adzuna result can be checked.
