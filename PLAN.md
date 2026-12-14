# Build Plan

Working core first. Extras only after the core passes both sample runs.

## Stack
| Need | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | Strongly preferred by the assessment |
| Agent | LangGraph `StateGraph` | Required |
| Tools / models | LangChain `@tool`, `init_chat_model` | Required |
| Model | Gemini or GPT via one `.env` key | Cheap, good tool calling |
| Jobs data | Adzuna API | Recommended in the doc, free key |
| Validation | Pydantic v2 | Required for the brief |
| UI | Streamlit (thin) | Handles the pause with little code |

## Graph
```
start -> intake -> need_clarification? --yes--> clarify (interrupt) --> plan
                                    \--no------------------------------> plan
plan -> review_plan (interrupt) -> fetch -> check_count --too few, tries < 2--> broaden --> fetch
                                                 \--enough or out of tries----------> analyse
analyse -> write_brief -> END
```
Nodes: `intake`, `clarify`, `plan`, `review_plan`, `fetch`, `broaden`, `analyse`, `write_brief`.

## State (typed)
| Field | Type | Purpose |
|---|---|---|
| `request` | `HiringRequest` | role, location, seniority, remote, currency |
| `questions` | `list[str]` | questions shown at the pause |
| `answers` | `list[str]` | user replies, merged back into `request` |
| `search_plan` | `SearchPlan` | titles, location, days_back, target_count |
| `broaden_count` | `int` | 0..2, drives the retry edge |
| `raw_postings` | `list[RawPosting]` | deduped API results |
| `batches` | `list[BatchSummary]` | per-batch LLM analysis |
| `brief` | `MarketBrief` | final Pydantic output |
| `run_notes` | `RunNotes` | questions, counts, assumptions, errors |

Reducers: `raw_postings` and `batches` append, so `Send` batches merge safely.

## Decisions to fix now
- **Target postings**: 40. **Too few**: under 10 relevant.
- **Retry 1**: drop the location filter to the wider region, add title variants.
- **Retry 2**: widen to 30 days, all seniority levels.
- **Batch size**: 50 postings per batch (hard limit 200 before batching).
- **Confidence**: High = 25+ postings and one side of the evidence holds in 70%+ of them; Medium = 10–24 postings or mixed; Low = under 10.
- **Plan review**: second `interrupt()` after `plan`, with approve or edit; `pause_plan` in the state turns it off.
- **Outlook**: from posting count vs. total market pull, pay spread, and skill concentration. Rule table in code, reason string in the brief.
- **Salary**: keep hourly and annual separate, convert hourly to annual with 2080 h, drop other currencies unless convertible, report the count dropped.

## Order of work
1. Repo skeleton, `.env.example`, config loader, state models, API client smoke test.
2. Graph end to end with stub analysis: intake -> plan -> fetch -> brief.
3. Add `interrupt()` + checkpointer, prove the resume on "Engineer, Texas".
4. Pydantic brief, prompts, batching merge.
5. Retry loop, salary and skill normalisation, rate limit/timeout handling.
6. Streamlit UI, two sample runs, README, write-up.
7. Only then: Send API parallelism, deploy, Store memory.

## Failure modes to write down honestly
- Adzuna coverage is uneven by country and role.
- Salary data is sparse; disclosure share is itself an estimate.
- LLM skill extraction can miss synonyms that are not in the merge list.
- "Enough postings" is a heuristic, not a market truth.
