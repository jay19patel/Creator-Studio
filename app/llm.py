"""One LLM call: auto-tag a video by content type. Uses LiteLLM so the model
can be swapped by changing LLM_MODEL in .env (gpt-4o-mini, claude-3-5-haiku,
gemini/gemini-1.5-flash, ...) without touching this code — LiteLLM reads
each provider's own API key from the environment (OPENAI_API_KEY,
ANTHROPIC_API_KEY, etc.), so set whichever one matches LLM_MODEL.

Never raises: a missing key, a network error, or a malformed reply all just
mean "leave it untagged" — auto-tagging is a convenience, not a required
step, and a user can always set the tag by hand on /channel regardless.
"""

from __future__ import annotations

import logging

from app.config import get_settings
from app.content_tags import VIDEO_TAGS

logger = logging.getLogger(__name__)

_OPTIONS = [t for t in VIDEO_TAGS if t != "untagged"]


def classify_video_tag(title: str, description: str = "") -> str:
    settings = get_settings()
    if not settings.llm_model:
        return ""
    try:
        import litellm

        resp = litellm.completion(
            model=settings.llm_model,
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Classify this YouTube video into exactly one of these categories: "
                        f"{', '.join(_OPTIONS)}.\n"
                        f"Reply with only the single matching word, nothing else.\n\n"
                        f"Title: {title}\n"
                        f"Description: {(description or '')[:500]}"
                    ),
                }
            ],
            timeout=20,
            max_tokens=10,
        )
        tag = resp["choices"][0]["message"]["content"].strip().lower()
        return tag if tag in _OPTIONS else ""
    except Exception:
        logger.warning("LLM tag classification failed for %r", title, exc_info=True)
        return ""
