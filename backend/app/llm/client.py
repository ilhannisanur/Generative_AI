"""Anthropic client and the model settings shared by every agent."""

import anthropic

from app.config import get_settings

MODEL = "claude-opus-5-5"
# Re-runs a request refused by the safety classifiers on a fallback model.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def make_client() -> anthropic.Anthropic:
    """Uses ANTHROPIC_API_KEY when configured, otherwise the `ant auth login` profile."""
    api_key = get_settings().anthropic_api_key
    if api_key is not None:
        return anthropic.Anthropic(api_key=api_key.get_secret_value())
    return anthropic.Anthropic()


def make_async_client() -> anthropic.AsyncAnthropic:
    """Async variant of `make_client`, for the agent loop."""
    api_key = get_settings().anthropic_api_key
    if api_key is not None:
        return anthropic.AsyncAnthropic(api_key=api_key.get_secret_value())
    return anthropic.AsyncAnthropic()
