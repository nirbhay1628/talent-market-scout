"""Adzuna jobs API client and the LangChain tools the model can call."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx
from langchain_core.tools import tool

from talent_scout.config import get_settings
from talent_scout.models import RawPosting

BASE_URL = "https://api.adzuna.com/v1/api/jobs"
RESULTS_PER_PAGE = 50
MAX_PAGES = 4
TIMEOUT_SECONDS = 20.0


class JobsAPIError(RuntimeError):
    """A jobs API call failed after retries."""


# Adzuna country codes we can search.
COUNTRY_WORDS: dict[str, tuple[str, ...]] = {
    "in": ("india", "bangalore", "bengaluru", "mumbai", "delhi", "new delhi", "hyderabad", "pune", "chennai", "kolkata", "gurgaon", "gurugram", "noida"),
    "gb": ("uk", "united kingdom", "england", "scotland", "wales", "london", "manchester", "birmingham", "leeds"),
    "us": ("usa", "united states", "us", "texas", "california", "new york", "florida", "illinois", "washington", "georgia", "arizona", "massachusetts", "colorado", "ohio", "michigan", "pennsylvania", "new jersey", "north carolina", "virginia", "austin", "dallas", "houston", "seattle", "boston", "chicago", "denver"),
    "ca": ("canada", "toronto", "vancouver", "montreal", "ontario"),
    "au": ("australia", "sydney", "melbourne", "brisbane", "perth"),
    "de": ("germany", "berlin", "munich", "hamburg"),
    "fr": ("france", "paris", "lyon"),
    "nl": ("netherlands", "amsterdam", "rotterdam"),
    "sg": ("singapore",),
    "nz": ("new zealand", "auckland", "wellington"),
    "za": ("south africa", "johannesburg", "cape town"),
    "br": ("brazil", "sao paulo", "rio de janeiro"),
    "it": ("italy", "milan", "rome"),
    "es": ("spain", "madrid", "barcelona"),
    "at": ("austria", "vienna"),
    "ch": ("switzerland", "zurich"),
    "pl": ("poland", "warsaw"),
    "mx": ("mexico", "mexico city"),
}


def infer_country(location: str, default: str | None = None) -> str | None:
    """Find the Adzuna country code named by the location text."""
    text = f" {location.lower().strip()} "
    for code, words in COUNTRY_WORDS.items():
        for word in words:
            if f" {word} " in text or text.strip() == word:
                return code
    return default


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _to_posting(raw: dict[str, Any], source: str = "adzuna") -> RawPosting | None:
    title = (raw.get("title") or "").strip()
    if not title:
        return None
    company = ((raw.get("company") or {}).get("display_name") or "Unknown").strip()
    location = ((raw.get("location") or {}).get("display_name") or "").strip()
    return RawPosting(
        id=str(raw.get("id") or f"{source}:{title}:{company}"),
        title=title,
        company=company,
        location=location,
        description=(raw.get("description") or "")[:4000],
        created=_parse_date(raw.get("created")),
        redirect_url=raw.get("redirect_url"),
        salary_min=raw.get("salary_min"),
        salary_max=raw.get("salary_max"),
        salary_is_predicted=bool(raw.get("salary_is_predicted")),
        source=source,
    )


def _request_with_retry(url: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET with retry on rate limits, timeouts and 5xx errors."""
    settings = get_settings()
    settings.require_jobs_api()
    params = {
        **params,
        "app_id": settings.adzuna_app_id,
        "app_key": settings.adzuna_app_key,
        "content-type": "application/json",
    }
    delays = [1.0, 3.0, 7.0]
    last_error = "unknown error"
    for attempt, delay in enumerate([0.0, *delays]):
        if delay:
            time.sleep(delay)
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS) as client:
                response = client.get(url, params=params)
            if response.status_code == 200:
                return response.json()
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {response.status_code}"
                continue
            if response.status_code in (401, 403):
                raise JobsAPIError(
                    "Adzuna rejected the credentials (HTTP "
                    f"{response.status_code}). Check ADZUNA_APP_ID and ADZUNA_APP_KEY."
                )
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
            break
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            continue
    raise JobsAPIError(f"Adzuna request failed after retries ({last_error}).")


def fetch_postings(
    what: str,
    where: str = "",
    days_old: int = 30,
    pages: int = 1,
    country: str | None = None,
) -> list[RawPosting]:
    """Fetch postings for one query. Returns [] on a soft failure-free empty result."""
    settings = get_settings()
    country = (country or settings.adzuna_country).lower()
    postings: list[RawPosting] = []
    for page in range(1, max(1, min(pages, MAX_PAGES)) + 1):
        params: dict[str, Any] = {
            "results_per_page": RESULTS_PER_PAGE,
            "what": what,
            "max_days_old": max(1, days_old),
            "sort_by": "date",
        }
        if where:
            params["where"] = where
        data = _request_with_retry(f"{BASE_URL}/{country}/search/{page}", params)
        results = data.get("results") or []
        for raw in results:
            posting = _to_posting(raw)
            if posting is not None:
                postings.append(posting)
        if len(results) < RESULTS_PER_PAGE:
            break
    return postings


@tool
def search_jobs(what: str, where: str = "", days_old: int = 30, pages: int = 1) -> str:
    """Search live job postings by keyword and location.

    Args:
        what: Job title or keyword to search for, e.g. "Data Analyst".
        where: City, state or region, e.g. "Bangalore" or "Texas".
        days_old: Only return postings newer than this many days.
        pages: How many result pages to fetch (50 postings per page, max 4).

    Returns:
        A short text summary: how many postings were found, and the first
        few titles with company names. Use it to decide the next search.
    """
    try:
        postings = fetch_postings(what=what, where=where, days_old=days_old, pages=pages)
    except JobsAPIError as exc:
        return f"ERROR: {exc} Try a broader search or fewer pages."
    if not postings:
        return f"No postings for what={what!r} where={where!r}, {days_old} days back."
    sample = "; ".join(f"{p.title} @ {p.company}" for p in postings[:5])
    return f"Found {len(postings)} postings for what={what!r} where={where!r}. Examples: {sample}"


def dedupe(postings: list[RawPosting]) -> tuple[list[RawPosting], int]:
    """Remove duplicates by id, then by normalised title+company+location."""
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    kept: list[RawPosting] = []
    for posting in postings:
        title_company = (
            posting.title.lower().strip(),
            posting.company.lower().strip(),
            posting.location.lower().strip(),
        )
        if posting.id in seen_ids or title_company in seen_keys:
            continue
        seen_ids.add(posting.id)
        seen_keys.add(title_company)
        kept.append(posting)
    return kept, len(postings) - len(kept)


def trim_to_limit(postings: list[RawPosting], limit: int) -> tuple[list[RawPosting], int]:
    """Keep the newest `limit` postings. Returns (kept, dropped)."""
    if len(postings) <= limit:
        return postings, 0
    ordered = sorted(
        postings,
        key=lambda p: p.created or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return ordered[:limit], len(postings) - limit
