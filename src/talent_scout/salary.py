"""Salary normalisation: one currency, one period, plus percentiles."""

from __future__ import annotations

import re
import statistics

from talent_scout.models import PayStats, RawPosting, SalaryRecord

HOURS_PER_YEAR = 2080
HOURLY_WORDS = ("hour", "hourly", "/hr", "per hr", "an hour")
ANNUAL_WORDS = ("year", "annual", "annum", "yearly")


def _detect_period(text: str) -> str | None:
    lowered = text.lower()
    if any(word in lowered for word in HOURLY_WORDS):
        return "hour"
    if any(word in lowered for word in ANNUAL_WORDS):
        return "year"
    return None


def normalise(posting: RawPosting, target_currency: str = "USD") -> SalaryRecord | None:
    """Return annual pay in `target_currency`, or None when we cannot trust it.

    Adzuna returns amounts in the country's currency. We only keep postings
    whose currency matches the requested one, so we never silently mix
    currencies. Hourly figures are multiplied by 2080 hours.
    """
    low, high = posting.salary_min, posting.salary_max
    if low is None and high is None:
        # Many markets (India, for one) send no structured pay. Read the text.
        parsed = parse_salary_from_text(posting.description)
        if parsed is None:
            return None
        low, high = parsed
    low = low if low is not None else high
    high = high if high is not None else low
    assert low is not None and high is not None
    if low <= 0 or high <= 0 or high < low:
        return None

    period = _detect_period(posting.description[:1500]) or _detect_period(posting.title)
    was_hourly = False
    if period == "hour":
        low *= HOURS_PER_YEAR
        high *= HOURS_PER_YEAR
        was_hourly = True
    elif period is None:
        # No word says hourly, and the numbers are too small to be a yearly
        # salary in any currency we support: treat as hourly.
        if high < 1000:
            low *= HOURS_PER_YEAR
            high *= HOURS_PER_YEAR
            was_hourly = True

    return SalaryRecord(
        annual_min=round(low, 2),
        annual_max=round(high, 2),
        currency=target_currency,
        was_hourly=was_hourly,
    )


def compute_pay_stats(
    postings: list[RawPosting],
    currency: str = "USD",
    clearly_wrong_high: float = 2_000_000,
) -> PayStats:
    """Median, middle 50%, and the share of postings that disclose pay."""
    records: list[SalaryRecord] = []
    dropped = 0
    for posting in postings:
        record = normalise(posting, currency)
        if record is None or record.annual_max > clearly_wrong_high:
            dropped += 1
            continue
        records.append(record)

    if not records:
        return PayStats(currency=currency, disclosure_share=0.0, dropped_count=dropped)

    # Use the midpoint of each range so every posting counts once.
    midpoints = sorted((r.annual_min + r.annual_max) / 2 for r in records)
    return PayStats(
        currency=currency,
        median=round(statistics.median(midpoints), 2),
        p25=round(_percentile(midpoints, 0.25), 2),
        p75=round(_percentile(midpoints, 0.75), 2),
        disclosure_share=round(len(records) / max(1, len(postings)), 3),
        disclosed_count=len(records),
        dropped_count=dropped,
    )


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


CURRENCY_SYMBOLS = {
    "USD": "$", "INR": "\u20b9", "GBP": "\u00a3", "EUR": "\u20ac",
    "CAD": "C$", "AUD": "A$", "SGD": "S$",
}


def format_money(value: float | None, currency: str = "USD") -> str:
    if value is None:
        return "n/a"
    symbol = CURRENCY_SYMBOLS.get(currency.upper(), currency.upper() + " ")
    if value >= 100_000:
        return f"{symbol}{value / 1000:,.0f}k"
    return f"{symbol}{value:,.0f}"


def infer_currency(location: str, default: str = "USD") -> str:
    """Best-effort currency from the location text."""
    text = location.lower()
    if any(k in text for k in ("india", "bangalore", "bengaluru", "mumbai", "delhi", "hyderabad", "pune", "chennai")):
        return "INR"
    if any(k in text for k in ("uk", "united kingdom", "london", "manchester", "england")):
        return "GBP"
    if any(k in text for k in ("germany", "berlin", "munich", "france", "paris", "spain", "madrid", "netherlands", "amsterdam")):
        return "EUR"
    if any(k in text for k in ("canada", "toronto", "vancouver")):
        return "CAD"
    if any(k in text for k in ("australia", "sydney", "melbourne")):
        return "AUD"
    if any(k in text for k in ("singapore",)):
        return "SGD"
    return default


_AMOUNT = re.compile(r"(\d[\d,.]*)\s*(k|m)?", re.IGNORECASE)


def parse_salary_from_text(text: str) -> tuple[float, float] | None:
    """Fallback parser for descriptions like '$90,000 - $110,000 a year'."""
    match = re.search(
        r"([$£€₹]\s?\d[\d,.]*\s*[kKmM]?)\s*(?:-|to|\u2013)\s*([$£€₹]?\s?\d[\d,.]*\s*[kKmM]?)",
        text,
    )
    if not match:
        return None
    values = []
    for group in match.groups():
        m = _AMOUNT.search(group.replace("$", "").replace("£", "").replace("€", "").replace("₹", ""))
        if not m:
            return None
        number = float(m.group(1).replace(",", ""))
        if m.group(2) and m.group(2).lower() == "k":
            number *= 1000
        elif m.group(2) and m.group(2).lower() == "m":
            number *= 1_000_000
        values.append(number)
    return values[0], values[1]
