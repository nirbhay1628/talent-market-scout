"""Typed data models for the Talent Market Scout Agent."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


# --------------------------------------------------------------------------
# Input
# --------------------------------------------------------------------------
class HiringRequest(BaseModel):
    """What the user asked for, after any clarification."""

    role: str = Field(description="Job title as given by the user, e.g. 'Data Analyst'.")
    location: str = Field(description="Location as given, e.g. 'Bangalore' or 'Texas'.")
    seniority: str | None = Field(default=None, description="e.g. junior, mid, senior, lead.")
    work_mode: Literal["remote", "hybrid", "onsite", "any"] = "any"
    currency: str = Field(default="USD", description="ISO 4210 code for pay reporting.")
    extra_notes: str | None = None


class SearchPlan(BaseModel):
    """What we will ask the jobs API for."""

    title_variants: list[str] = Field(min_length=1, max_length=5)
    location: str
    country: str = "us"
    days_back: int = Field(default=30, ge=1, le=180)
    target_postings: int = Field(default=40, ge=10, le=200)
    rationale: str = ""


# --------------------------------------------------------------------------
# Raw data
# --------------------------------------------------------------------------
class RawPosting(BaseModel):
    """One posting from the jobs API, kept close to the source."""

    id: str
    title: str
    company: str
    location: str
    description: str = ""
    created: datetime | None = None
    redirect_url: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: bool = False
    source: str = "adzuna"

    @property
    def age_days(self) -> int | None:
        if self.created is None:
            return None
        return max(0, (datetime.now(timezone.utc) - self.created).days)


class SalaryRecord(BaseModel):
    """One normalised pay figure."""

    annual_min: float
    annual_max: float
    currency: str
    was_hourly: bool = False


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------
class Confidence(str, Enum):
    high = "High"
    medium = "Medium"
    low = "Low"


class Outlook(str, Enum):
    favourable = "Favourable"
    competitive = "Competitive"
    hard_to_fill = "Hard to fill"


class SkillCount(BaseModel):
    skill: str
    count: int = Field(ge=0)
    share: float = Field(ge=0, le=1, description="Share of analysed postings that mention it.")


class EmployerCount(BaseModel):
    employer: str
    count: int


class DemandStats(BaseModel):
    postings_analysed: int = 0
    median_age_days: float | None = None
    top_employers: list[EmployerCount] = Field(default_factory=list)


class PayStats(BaseModel):
    currency: str = "USD"
    period: Literal["year"] = "year"
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    disclosure_share: float = Field(default=0.0, ge=0, le=1)
    disclosed_count: int = 0
    dropped_count: int = Field(default=0, description="Postings whose pay we could not normalise.")


class BatchSummary(BaseModel):
    """What one LLM batch returns. Merged across batches afterwards."""

    batch_index: int = 0
    postings_in_batch: int = 0
    skills: list[SkillCount] = Field(default_factory=list)
    employers: list[EmployerCount] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class PostingSkills(BaseModel):
    """Skills found in one posting. Used to count once per posting."""

    posting_id: str
    skills: list[str] = Field(default_factory=list)


class SkillExtraction(BaseModel):
    """What the LLM returns for one batch of postings."""

    postings: list[PostingSkills] = Field(default_factory=list)


class Insight(BaseModel):
    text: str
    confidence: Confidence
    evidence_count: int = Field(ge=0, description="Postings behind this insight.")
    caveat: str | None = None


class Recommendation(BaseModel):
    job_title: str
    salary_band: str
    top_skills: list[str] = Field(min_length=1, max_length=8)


class OutlookVerdict(BaseModel):
    outlook: Outlook
    reason: str = Field(max_length=200)


class RunNotes(BaseModel):
    questions_asked: list[str] = Field(default_factory=list)
    answers_given: list[str] = Field(default_factory=list)
    plan_approved: bool | None = None
    plan_edits: list[str] = Field(default_factory=list)
    postings_fetched: int = 0
    postings_analysed: int = 0
    duplicates_removed: int = 0
    broaden_attempts: int = 0
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("assumptions", "warnings", "plan_edits")
    @classmethod
    def _strip(cls, v: list[str]) -> list[str]:
        return [s.strip() for s in v if s and s.strip()]


class MarketBrief(BaseModel):
    """The deliverable a CSM would hand to a client."""

    request: HiringRequest
    search_plan: SearchPlan
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    summary: str = Field(description="2-3 sentences.")
    demand: DemandStats
    pay: PayStats
    top_skills: list[SkillCount] = Field(default_factory=list)
    insights: list[Insight] = Field(min_length=1)
    recommendations: Recommendation
    outlook: OutlookVerdict
    run_notes: RunNotes

    def to_markdown(self) -> str:
        """Render the brief as readable Markdown."""
        from talent_scout.render import brief_to_markdown

        return brief_to_markdown(self)


class BriefNarrative(BaseModel):
    """The written parts of the brief, produced by the LLM."""

    summary: str
    insights: list[Insight] = Field(min_length=1)
    recommendations: Recommendation
    outlook: OutlookVerdict
