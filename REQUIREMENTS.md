# Talent Market Scout Agent — Requirements Checklist

Source: Joveo AI Enablement Intern technical assessment.
Do not commit the assessment PDF.

**Legend:** `[x]` done and checked · `[~]` written but not checked with real data · `[ ]` not started

## Status at a glance
| Part | State |
|---|---|
| Code core (graph, state, tools, brief) | Built. 10 logic checks pass. |
| Live run against Adzuna + Gemini | **Working.** Two runs done and saved in `samples/`. |
| Web UI, deploy, parallel batches, memory | Not started. |
| README, write-up, video | README and write-up done. Video not started. |
| Git commits / public repo | **Done.** 9 commits, public repo, pushed. |

## 0. Project shape
- [x] Python
- [x] LangGraph + LangChain (no substitutes)
- [x] Repo is public on GitHub: https://github.com/nirbhay1628/talent-market-scout
- [x] Assessment PDF is excluded (`.gitignore`)

## 1. Agent flow
- [x] Intake: role, location, seniority, work mode, currency
- [x] Everything stored in one typed graph state
- [x] Clarify: pause and ask 1–3 targeted questions
- [x] Pause resumes from the same node with answers added to state
- [x] Clear request skips the pause
- [x] Plan: title variants, location, date range, target count
- [x] Fetch: real postings through tool calling (live runs done)
- [x] Duplicates removed
- [x] Too few postings -> broaden, retry at most 2 times
- [x] After 2 retries -> continue and state the shortfall in the brief
- [x] Analyse: postings split into batches and merged (a 197-posting run used 4 batches)
- [x] Brief written as JSON and Markdown

## 2. Analysis dimensions
- [x] Demand: posting count, median age, top employers
- [x] Pay: median, middle 50%, share that discloses pay
- [x] One currency and one period (yearly)
- [x] Skills counted once per posting
- [x] Spelling variants merged (Postgres = PostgreSQL)

## 3. Brief content
- [x] Summary, 2–3 sentences
- [x] Insights with a confidence tag and posting count
- [x] Recommendations: title, salary band, top skills
- [x] Exactly one outlook, with a one-line reason
- [x] Run notes: questions, answers, postings, assumptions
- [x] Confidence thresholds justified in the write-up (`WRITEUP.md`)

## 4. Edge cases
- [~] More than 200 postings (trim to newest 200, code is written, not hit on live data)
- [~] Niche role or small location (retry path written, not tested on live data)
- [x] Vague request (asks questions)
- [x] Vague answer (kept as an assumption, no crash)
- [x] Missing salary data (Bangalore run: 2 of 67 postings disclose pay, brief says "not enough disclosed pay")
- [x] Hourly vs annual salary (hourly × 2080)
- [x] Rate limit, timeout, 5xx (retry with backoff)
- [x] Bad credentials (clear error, no crash)
- [x] LLM failure (rule-based plan and narrative fallback)

## 5. Must-have technical
- [x] LangGraph `StateGraph` with typed state
- [x] `interrupt()` for the pause
- [x] `Command(resume=...)` to resume
- [x] Checkpointer, resume on the same thread id
- [x] Conditional edge: clarify vs skip
- [x] Conditional edge: enough postings vs fetch again
- [x] Jobs API wrapped as a `@tool`
- [x] Tool bound to the model (`bind_tools`), model chooses the arguments
- [x] Brief built from Pydantic models

## 6. Recommended
- [ ] Minimal web UI that handles the pause
- [ ] Deployed app with an open link
- [x] Second pause: user approves or edits the search plan (`review_plan` node, `--plan-edit`, `--no-plan-review`)
- [ ] Parallel batch analysis with the `Send` API
- [x] Fallback model when the LLM output is malformed

## 7. Stretch
- [ ] LangGraph `Store` long-term memory

## 8. Deliverables
- [x] Meaningful commit messages
- [x] `README.md`: what it does, setup, how to run, known limitations
- [x] `.env.example`
- [x] No secrets in the repo (`.env` is gitignored)
- [x] `samples/clear_run/` -> brief.json, brief.md (Data Analyst, Bangalore)
- [x] `samples/ambiguous_run/` -> brief.json, brief.md (questions and answers are in the run notes of the brief)
- [x] One-page write-up: `WRITEUP.md` and `Talent_Market_Scout_Design_Write-Up.pdf`
- [ ] Demo walkthrough video, 2–3 min
- [ ] Submission: repo link + write-up link + walkthrough link

## 9. Rules
- [x] No off-the-shelf salary or labour-market product as the core
- [ ] You can explain every part of the code (you must read it; I can walk you through it)
- [x] No scraping where terms forbid it (official API only)
- [ ] Ready for a live run on an unseen role

## 10. Live run results

### Clear run — Data Analyst, Bangalore, INR
- 67 relevant postings. No questions; the plan was approved at the second pause.
- Pay: 2 of 67 disclose. Brief says "not enough disclosed pay".
- Top skills: Data Analytics 19, ETL 15, Data Modelling 11, SQL 9.
- Outlook: Competitive.

### Ambiguous run — Engineer, Texas
- Paused with 3 questions. Answers: `software engineer`, `Austin`, `mid-level`.
- 74 relevant postings. Pay disclosed in 100% of postings.
- Median $161k, p25 $126k, p75 $196k.
- Top employers: Amazon 8, Oracle 8, Deloitte 5.

### Bugs found by the live runs, now fixed
- [x] Retired Gemini model names returned 404.
- [x] Adzuna country was forced to `us` for Bangalore. Now guessed from the location.
- [x] Text salary parser was not used. Now reads pay from the description.
- [x] Skill keyword fallback matched letters inside words ("R" matched every posting). Now whole word only.
- [x] Off-topic postings were kept. Now filtered by title words.
- [x] Gemini 429 bursts. Now retries with backoff, and `gemini-3.5-flash-lite` is the default.

## 11. Next actions
1. Demo video, 2–3 min, unlisted link.
2. Streamlit UI that handles the pause.
3. Test the broaden path and a niche role on live data.

## 12. Score targets
| Area | Weight |
|---|---|
| Graph architecture & state design | 25% |
| Human-in-the-loop & robustness | 20% |
| Output quality | 20% |
| Prompting & structured output | 15% |
| Code quality & README | 10% |
| Good-to-have & stretch | 5% |
| Write-up | 5% |
