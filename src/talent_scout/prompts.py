"""Prompts. Kept in one place so they are easy to review and tune."""

from __future__ import annotations

PLAN_PROMPT = """You plan a job-market search. Return a search plan only.

Hiring request:
- Role: {role}
- Location: {location}
- Seniority: {seniority}
- Work mode: {work_mode}

Rules:
1. title_variants: 1 to 4 realistic job titles employers actually post for this
   role. Do not invent senior titles the request did not imply.
2. Keep the location the user gave. If it is a whole state or country, keep it
   as given; the jobs API handles regions.
3. days_back: 30 normally, 60 for niche roles, 14 only if the user asked for
   very fresh postings.
4. target_postings: 40 normally, lower (20-30) for niche roles.
5. rationale: one sentence on why these titles and window.
"""

CLARIFY_PROMPT = """You check whether a hiring request is clear enough to search.

Request:
- Role: {role}
- Location: {location}
- Seniority: {seniority}
- Work mode: {work_mode}

Return 1 to 3 short questions ONLY if the request is genuinely ambiguous, for
example a role that maps to several professions ("Engineer" -> software, civil,
mechanical) or a location that is a whole state or country when a city would
change the answer.
If the request is clear, return an empty question list.
Never ask about things you can reasonably assume (currency, date range, page count).
"""

SKILL_EXTRACTION_PROMPT = """Extract skills from job postings. Do not summarise.

For EACH posting below, return the technologies, tools, platforms, methods and
named soft skills that the posting asks for. Copy the words used in the posting.
Keep them short (1-4 words). Do not include benefits, company names, degrees or
locations. An empty list is valid for a posting with no clear skills.

Return one entry per posting, using the posting id exactly as given.

Postings:
{postings_block}
"""

BRIEF_PROMPT = """Write the text parts of a talent market brief. Use ONLY the
computed facts below. Never invent a number, employer or skill.

Request: {role} in {location} (seniority: {seniority}, mode: {work_mode})
Postings analysed: {analysed} (fetched {fetched}, duplicates removed {dupes}, broaden attempts {broades})
Pay in {currency} per year: median {median}, p25 {p25}, p75 {p75}; {pay_note}
Median posting age: {median_age} days
Top employers: {employers}
Top skills: {skills}
Search titles used: {titles}
Data caveats: {caveats}

Rules:
1. summary: 2-3 sentences. Say the market size (posting count), the pay picture
   and the hiring difficulty. Plain language, no hype.
2. insights: 4 to 6 findings. Each has:
   - text: one specific finding, with the number inline.
   - confidence: High, Medium or Low, using the bands below.
   - evidence_count: how many postings support it. Use the real counts above.
   - caveat: required when confidence is Medium or Low, else null.
3. recommendations: one job title to post, a salary band as a string
   (for example "USD 95k-115k"), and 5 to 8 top skills, in the order a job
   description should lead with them.
4. outlook: exactly one of Favourable, Competitive, Hard to fill, with a
   one-sentence reason that cites the numbers.
5. If the pay note says the pay sample is too thin, say pay is not reliable.
   Do not quote a median or a salary band in that case.

Confidence bands:
- High: 25 or more postings, and the finding holds for most of them.
- Medium: 10 to 24 postings, or the evidence is mixed.
- Low: fewer than 10 postings, or the data is thin (little pay disclosure,
  very recent sample only). Directional only.
"""
