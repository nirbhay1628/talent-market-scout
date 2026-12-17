# Talent Market Scout Agent

An agent that answers a hiring question with live market evidence. You give it a role and a place. It asks for missing detail, searches live job postings, counts what the postings say, and writes a short market brief as JSON and Markdown.

Built with LangGraph and LangChain. Model provider: Google Gemini. Job data: the Adzuna jobs API.

**Live web app:** https://nirbhay1628-talent-market-scout-app-c5wnwl.streamlit.app

Design write-up, covering architecture, human-in-the-loop, failure modes and what's next: [WRITEUP.md](WRITEUP.md) · [PDF](Talent_Market_Scout_Design_Write-Up.pdf)

## What it does

1. **Intake.** Reads the role, location, seniority, work mode and currency.
2. **Clarify.** If the request is vague ("Engineer", "Texas"), the graph **pauses** and asks up to three questions. Your answers change the request.
3. **Plan.** The model proposes job title variants, a date window and a target number of postings.
4. **Review the plan.** The graph **pauses again** and shows the plan. Approve it, or edit the titles, location, date window or target.
5. **Fetch.** The model calls an Adzuna search tool. Postings are de-duplicated. If there are fewer than 10, the graph widens the search, at most twice.
6. **Analyse.** Counts, pay and employers are computed in code. Skills are extracted by the model in batches, once per posting.
7. **Write.** The model writes the summary, insights, recommendations and one outlook from the computed facts. Then the brief is saved.

## Setup

You need Python 3.11 or newer, a Gemini API key, and a free Adzuna key.

```bash
python -m venv .venv
source .venv/Scripts/activate    # Windows Git Bash; on macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Get the keys:
- Gemini: https://aistudio.google.com/apikey
- Adzuna: https://developer.adzuna.com/

Put them in `.env`:

```ini
GOOGLE_API_KEY=...
ADZUNA_APP_ID=...
ADZUNA_APP_KEY=...
```

Leave `LLM_MODEL` and `LLM_FALLBACK_MODEL` as they are in `.env.example`, unless your account does not serve those models.

## How to run

Use a clear request. No questions are asked.

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m talent_scout "Data Analyst" "Bangalore" --currency INR --non-interactive
```

Use a vague request. The agent asks questions in the terminal.

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m talent_scout "Engineer" "Texas"
```

Give the answers on the command line instead. One `--answer` for each question, in order.

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m talent_scout "Engineer" "Texas" \
  --answer "software engineer" --answer "Austin" --answer "mid-level" --non-interactive
```

Options:

| Flag | Default | Meaning |
|---|---|---|
| `--seniority` | none | e.g. `mid`, `senior` |
| `--work-mode` | `any` | `remote`, `hybrid`, `onsite`, `any` |
| `--currency` | `USD` | Pay currency in the brief |
| `--thread` | random | Thread id. Use it to resume a paused run. |
| `--out-dir` | `runs` | Where the brief files go |
| `--answer` | none | Pre-set answer, repeat once per question |
| `--plan-edit` | none | Edit the plan at the review pause, e.g. `location=Austin`. Repeat for more edits. |
| `--no-plan-review` | off | Skip the plan pause and fetch straight away |
| `--non-interactive` | off | Do not ask; approve the plan and send empty answers |

Each run writes `runs/<thread>.json` and `runs/<thread>.md`.

### Web UI

A small Streamlit page runs the same graph. It asks the questions as a form, shows the search plan with edit fields, and gives the brief. Below the brief it shows the retrieved postings, top skills and top employers as tables, then the JSON and Markdown download buttons.

The deployed app is at https://nirbhay1628-talent-market-scout-app-c5wnwl.streamlit.app. The free Streamlit Cloud app is public, so anyone with the link can spend your API quota.

```bash
PYTHONPATH=src .venv/Scripts/python.exe -m streamlit run app.py
```

The page opens at http://localhost:8501. (`PYTHONPATH=src` is not needed for the web page; `app.py` adds `src/` itself. The Streamlit Cloud build needs no path setting for the same reason.) Fill the form in the sidebar and press **Start search**. The page keeps the paused run in the browser session. The checkpointer keeps state in memory only, so a paused run does not survive a server restart.

#### Deploy on Streamlit Community Cloud

This repo is already deployed at https://nirbhay1628-talent-market-scout-app-c5wnwl.streamlit.app. To deploy a copy, the local **Deploy** button does not work from a plain git clone. Deploy from the Streamlit website instead:

1. Go to https://share.streamlit.io and sign in with GitHub.
2. Choose **Create app** and pick the repository `nirbhay1628/talent-market-scout`, branch `master`, main file `app.py`.
3. Open **Advanced settings** and paste the secrets:

   ```toml
   GOOGLE_API_KEY = "..."
   ADZUNA_APP_ID = "..."
   ADZUNA_APP_KEY = "..."
   ```

   `app.py` copies these secrets into the environment before it loads the config. Keep the three keys at the top level, with no `[section]` header above them. Quote each value, for example `ADZUNA_APP_ID = "12345678"`.
4. Choose a Python version of 3.11 or newer, then press **Deploy**.

The app reads the secrets on each page rerun, so a saved change applies on the next action. If the old value stays, open **Manage app** → three-dot menu → **Reboot app**.

The app needs the internet to reach Gemini and Adzuna. Remove the app or rotate the keys after review if the public link is a concern.

Run the logic checks:

```bash
PYTHONPATH=src .venv/Scripts/python.exe tests/test_core.py
```

## Design notes

### Graph

```
START -> intake -> (questions?) --yes--> clarify [interrupt] --> plan
                            \--no-------------------------------> plan
plan -> review_plan [interrupt] -> fetch -> (enough postings?) --no, tries < 2--> broaden --> fetch
                                                     \--yes or out of tries--------> analyse
analyse -> write_brief -> END
```

Eight nodes: `intake`, `clarify`, `plan`, `review_plan`, `fetch`, `broaden`, `analyse`, `write_brief`.

Two conditional edges:
- after `intake`: ask, or go straight to the plan.
- after `fetch`: broaden and fetch again, or analyse.

### Human in the loop

`clarify` calls `interrupt()` with the questions. The graph stops and the state is saved by a checkpointer. The caller answers with `Command(resume=[...])` on the same thread id, and the node continues from that line. `cli.py` loops until there is no interrupt, so one pause or several both work.

The second pause is `review_plan`. It shows the search plan and waits for an approval or an edit. An edit is text like `location=Austin; days_back=60; target_postings=80`. The code checks the edit against the same limits as the model's plan, ignores unknown fields with a warning, and writes the change into the run notes. Use `--plan-edit` to send edits from the command line, and `--no-plan-review` to skip this pause.

The checkpointer is `MemorySaver`, set up with a `JsonPlusSerializer` that allows this project's Pydantic models.

### Numbers come from code, words come from the model

The model does the parts that need language: the search plan, the tool call arguments, skill names, and the narrative. Every number in the brief (posting count, median age, pay median, middle 50%, disclosure share, skill counts, employers) is computed in Python from the postings. Then `_sanitise_narrative` clamps the model's evidence counts and replaces the salary band when the pay data is thin.

This keeps the brief true even when the model is careless.

### Rules, not a second model call

Ambiguity is detected with rules, not by asking the model. A role counts as broad when it is only a generic word ("Engineer", "Analyst"). A location counts as vague when it is a whole country, a US state, or empty. Vague answers ("any", "not sure") become written assumptions in the run notes. This is fast, free and easy to explain in an interview.

### Thresholds

| Setting | Value | Why |
|---|---|---|
| Target postings | 40 | Enough to see a pattern, small enough for a free API key |
| Minimum relevant | 10 | Below 10, one posting can change the answer |
| Broaden attempts | 2 | One more try is useful; three wastes quota |
| Batch size | 50 | Keeps each model prompt small |
| Hard limit | 200 | Caps cost and runtime |
| High confidence | 25+ postings | Rule of thumb for a stable median |
| Thin pay | under 10 disclosed | No salary band is quoted below this |

### Pay

Hourly pay is converted to yearly with 2080 hours. Pay is read from the structured fields first, then from the description text. A brief shows "not enough disclosed pay" when fewer than 10 postings give a figure, instead of a median built from a handful of ads.

### Skills

Postings go to the model in batches. Each batch returns a skill list per posting id. `skills.py` maps aliases to one name (Postgres = PostgreSQL) and counts each skill once per posting, so a word repeated in one ad does not inflate the count. If a batch fails twice, a whole-word keyword matcher runs instead, and the run notes say so.

## Known limitations

- **Adzuna cuts descriptions at about 500 characters.** Skill counts are lower than they would be with full text, and pay written in the middle of an ad is often missing.
- **Pay data is sparse, and uneven by country.** In the Bangalore sample, 2 of 67 postings disclosed pay. The brief says so rather than guessing.
- **Adzuna coverage differs by country and role.** A thin result can mean a thin market, or a thin data source.
- **The relevant-posting filter is a title word overlap.** It removes off-topic ads, but it can also drop a real posting whose title uses a different word.
- **"Enough postings" is a heuristic, not a market fact.**
- **The model's own limits apply.** The free Gemini tier allows few requests per day. The agent retries with backoff and uses a fallback model, but a long day of runs can still hit the cap.
- **State is in memory.** A paused run survives inside one Python process, not across restarts.
- **Adzuna is the only source.** No LinkedIn, Indeed or company career pages.

## Samples

Two runs, saved with their briefs:

- `samples/clear_run/` — Data Analyst, Bangalore, INR. No questions; the plan was approved at the second pause. 67 relevant postings. 2 disclose pay, so no salary band. Outlook: Hard to fill.
- `samples/ambiguous_run/` — Engineer, Texas. Paused with 3 questions. Answers: software engineer, Austin, mid-level. The plan was approved at the second pause. 72 relevant postings. Median $161k, middle 50% $126k–$196k. Outlook: Competitive.

## Project layout

```
src/talent_scout/
  config.py      env loading and settings
  models.py      Pydantic models: request, plan, posting, brief
  jobs_api.py    Adzuna client, the search_jobs tool, dedupe
  salary.py      pay parsing, normalisation, statistics
  skills.py      skill aliases, counting
  prompts.py     planner, skill extraction and brief prompts
  llm.py         model factory, retry helper
  graph.py       state, all nodes, routing, the pause
  render.py      Markdown output
  cli.py         command-line runner
app.py               Streamlit web UI over the same graph
tests/test_core.py   logic checks, no network needed
```

## Notes

- `.env` is not committed. `.env.example` shows the names only.
- The logic checks use fixed postings and a fake model, so they cost nothing and need no keys.
