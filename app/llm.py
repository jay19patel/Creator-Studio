"""LLM calls via LiteLLM. The model is a LiteLLM string set in Settings — a local
Ollama model ("ollama/qwen2.5:3b") or a cloud one (gpt-4o-mini, claude-3-5-haiku-...,
gemini/gemini-2.0-flash); LiteLLM reads each provider's API key from the environment,
which app/config.py fills from the saved settings.

Auto-tagging never raises: a missing model, an unreachable Ollama or a malformed reply
all mean "leave it untagged" — a user can always tag by hand on the Channel page.
"""

from __future__ import annotations

import logging

from app.config import get_settings
from app.content_tags import VIDEO_TAGS

logger = logging.getLogger(__name__)

_OPTIONS = [t for t in VIDEO_TAGS if t != "untagged"]


def complete(prompt: str, *, max_tokens: int = 200, timeout: int = 60) -> str:
    """One chat completion with the configured model. Raises on any failure."""
    import litellm

    s = get_settings()
    if not s.llm_model:
        raise RuntimeError("No AI model selected. Pick one in Settings.")
    extra = {"api_base": s.ollama_api_base} if s.llm_model.startswith("ollama") else {}
    resp = litellm.completion(
        model=s.llm_model,
        messages=[{"role": "user", "content": prompt}],
        timeout=timeout,
        max_tokens=max_tokens,
        **extra,
    )
    return resp["choices"][0]["message"]["content"].strip()


def classify_video_tag(title: str, description: str = "") -> str:
    if not get_settings().llm_model:
        return ""
    try:
        tag = complete(
            f"Classify this YouTube video into exactly one of these categories: {', '.join(_OPTIONS)}.\n"
            f"Reply with only the single matching word, nothing else.\n\n"
            f"Title: {title}\n"
            f"Description: {(description or '')[:500]}",
            max_tokens=10,
            timeout=20,
        ).lower()
        return tag if tag in _OPTIONS else ""
    except Exception:
        logger.warning("LLM tag classification failed for %r", title, exc_info=True)
        return ""
