"""Configuration and environment loading."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


class ConfigError(RuntimeError):
    """Raised when a required setting is missing."""


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    llm_fallback_model: str
    google_api_key: str | None
    adzuna_app_id: str | None
    adzuna_app_key: str | None
    adzuna_country: str
    target_postings: int
    min_relevant_postings: int
    max_broaden_attempts: int
    batch_size: int
    max_postings_hard_limit: int

    @property
    def has_llm(self) -> bool:
        return bool(self.google_api_key)

    @property
    def has_jobs_api(self) -> bool:
        return bool(self.adzuna_app_id and self.adzuna_app_key)

    def require_llm(self) -> None:
        if not self.has_llm:
            raise ConfigError(
                "GOOGLE_API_KEY is missing. Add it to .env (see .env.example)."
            )

    def require_jobs_api(self) -> None:
        if not self.has_jobs_api:
            raise ConfigError(
                "ADZUNA_APP_ID / ADZUNA_APP_KEY are missing. Get a free key at "
                "https://developer.adzuna.com/ and add them to .env (or to the app "
                "Secrets on Streamlit Cloud, then reboot the app)."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        llm_provider=os.getenv("LLM_PROVIDER", "google").strip().lower(),
        # flash-lite has the larger free-tier daily quota; flash is the fallback.
        llm_model=os.getenv("LLM_MODEL", "").strip() or "gemini-3.5-flash-lite",
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "").strip() or "gemini-3.5-flash",
        google_api_key=os.getenv("GOOGLE_API_KEY") or None,
        adzuna_app_id=os.getenv("ADZUNA_APP_ID") or None,
        adzuna_app_key=os.getenv("ADZUNA_APP_KEY") or None,
        adzuna_country=os.getenv("ADZUNA_COUNTRY", "us").strip().lower(),
        target_postings=_int("TARGET_POSTINGS", 40),
        min_relevant_postings=_int("MIN_RELEVANT_POSTINGS", 10),
        max_broaden_attempts=_int("MAX_BROADEN_ATTEMPTS", 2),
        batch_size=_int("BATCH_SIZE", 50),
        max_postings_hard_limit=_int("MAX_POSTINGS_HARD_LIMIT", 200),
    )
