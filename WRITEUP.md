# Talent Market Scout Agent

**Repo:** https://github.com/nirbhay1628/talent-market-scout

## The problem

A recruiter needs four answers for one role in one place: how many employers hire now, what pay looks like, which skills repeat, and whether the role is easy or hard to fill.

A chatbot answers from memory, so the answer looks the same whether the market is real or invented, and a vague request like "Engineer, Texas" becomes a confident paragraph instead of a question. This agent asks for the missing detail first, then answers with numbers taken from live job postings. When the evidence is thin, it says so.

## The graph

```
START -> intake -> (questions?) --yes--> clarify [interrupt] --> plan
                            \--no-------------------------------> plan
plan -> fetch -> (enough postings?) --no, tries < 2--> broaden --> fetch
                                 \--yes or out of tries--------> analyse
analyse -> write_brief -> END
```

Seven nodes, two conditional edges, one typed state.

`intake` normalises the request and picks a currency from the place name, so a Bangalore search does not report dollars. `plan` asks the model for title variants, a date window and a target count. `fetch` lets the model call `search_jobs`, an Adzuna search wrapped as a LangChain `@tool`: the model picks the words and pages, the code de-duplicates. `broaden` widens the search, first with more days and one more title, then with no location. `analyse` computes demand and pay in Python and extracts skills with the model in batches. `write_brief` returns a Pydantic `MarketBrief`.

## The pause

`clarify` calls `interrupt()` with up to three questions. The graph stops, and a `MemorySaver` checkpointer holds the state under the thread id. The caller resumes with `Command(resume=[...])`, and the node continues from that line, not from the start.

This saves cost and keeps the brief honest. A wrong guess wastes model calls and API quota; one short question costs almost nothing. Answers merge by rule: "software engineer" becomes the role, "Austin" the location, "mid-level" the seniority. A vague answer like "any" does not stop the run. It becomes a written assumption, so the reader sees what was guessed. The CLI loops until no interrupt remains, and `--answer` makes a paused run reproducible.

## Keeping the numbers honest

The model writes words; the code writes numbers. Posting count, median age, top employers, pay median, middle 50%, disclosure share and skill counts all come from Python over the real postings. Three guards sit on top:

1. **Skills count once per posting.** A word repeated five times in one ad counts once, and aliases merge first (Postgres and PostgreSQL are one skill).
2. **The narrative is checked after it is written.** `_sanitise_narrative` clamps each insight's evidence count to the postings analysed and adds a caveat to any medium or low confidence claim without one.
3. **Thin pay is not dressed up.** Under 10 disclosed salaries the band becomes "Not enough disclosed pay", whatever the model wrote. In the Bangalore run only 4 of 108 postings gave a figure, so the brief quotes no band instead of a median built from four ads.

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

## What the live runs showed

- **Data Analyst, Bangalore.** 108 relevant postings, no pause. 4 disclosed pay, so no band. Top skills: Data Analytics 19, ETL 15, Data Modelling 11, SQL 9. Outlook: Competitive.
- **Engineer, Texas.** Paused with three questions; answers were software engineer, Austin, mid-level. 74 postings, full pay disclosure, median $159k, middle 50% $132k–$197k. Top employers: Oracle 13, Amazon 6, Deloitte 6.

Both briefs are in `samples/`.

## Known limitations

- **Short descriptions.** Adzuna cuts ad text near 500 characters, so skill counts are lower than full text would give and pay written mid-ad is often lost.
- **Sparse, uneven pay data.** Disclosure varies by country and employer. The brief reports the share instead of hiding it.
- **One source.** Adzuna only, so a thin result may mean a thin market or a thin data source, and the agent cannot tell them apart.
- **Title-word filter.** Ads whose title shares no word with the role are dropped, which also drops real ads with an unexpected title.
- **One currency, one period.** Hourly pay converts at 2080 hours a year; cross-currency comparison is out of scope.
- **Free-tier limits.** Gemini's free tier allows few requests a day. Retries and a fallback model help, but a long day of runs can hit the cap.
- **In-memory state, no web UI.** A paused run lives inside one process, and the agent runs from the terminal.

## Next steps

A small Streamlit page over the same graph, so the questions appear as a form. Then a second pause to approve the search plan, since the plan is the cheapest place to catch a wrong search. Then the `Send` API for parallel batches, and a `Store` for memory of past searches.
