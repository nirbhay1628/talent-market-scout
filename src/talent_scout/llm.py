"""Model factory with clear errors and a cheap fallback."""

from __future__ import annotations

import time
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from talent_scout.config import ConfigError, get_settings


def get_chat_model(temperature: float = 0.0, fallback: bool = False) -> BaseChatModel:
    """Return the configured chat model.

    With fallback=True, switch to a cheaper model from the same provider.
    This is used when the main model returns malformed structured output.
    """
    settings = get_settings()
    settings.require_llm()
    provider = settings.llm_provider
    model = settings.llm_fallback_model if fallback else settings.llm_model

    if provider in ("google", "gemini"):
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=settings.google_api_key,
            temperature=temperature,
            max_retries=3,
        )
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model or "gpt-4o-mini", temperature=temperature, max_retries=2)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model or "claude-3-5-haiku-latest", temperature=temperature)

    raise ConfigError(f"Unsupported LLM_PROVIDER: {provider!r}")


def is_rate_limit(exc: BaseException) -> bool:
    """True when the provider refused the call because of a quota."""
    name = type(exc).__name__
    text = str(exc).lower()
    return "ratelimit" in name.lower() or "429" in text or "quota" in text


def invoke_with_retry(runnable: Any, messages: Any, waits: tuple[float, ...] = (15.0, 40.0)) -> Any:
    """Call a model or chain, waiting out free-tier rate limits.

    The free Gemini tier allows only a few requests per minute, so a burst of
    calls fails fast. Waiting and retrying keeps a run alive instead of
    dropping to the rule-based path.
    """
    last_error: BaseException | None = None
    for attempt, wait in enumerate((0.0, *waits)):
        if wait:
            time.sleep(wait)
        try:
            return runnable.invoke(messages)
        except Exception as exc:  # noqa: BLE001 - re-raised below if not a quota error
            if not is_rate_limit(exc):
                raise
            last_error = exc
    assert last_error is not None
    raise last_error
