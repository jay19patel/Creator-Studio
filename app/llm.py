"""LLM calls via LiteLLM. The model is a LiteLLM string set in Settings — a local
Ollama model ("ollama/qwen2.5:3b") or a cloud one (gpt-4o-mini, claude-3-5-haiku-...,
gemini/gemini-2.0-flash); LiteLLM reads each provider's API key from the environment,
which app/config.py fills from the saved settings.

Auto-tagging never raises: a missing model, an unreachable Ollama or a malformed reply
all mean "leave it untagged" — a user can always tag by hand on the Channel page.
"""

from __future__ import annotations

import json
import logging
import os

from app.config import get_settings
from app.content_tags import VIDEO_TAGS
from app.providers import run_chain

logger = logging.getLogger(__name__)

_OPTIONS = [t for t in VIDEO_TAGS if t != "untagged"]


# model-name prefix -> (settings field, env var) holding that cloud provider's key
_CLOUD_KEYS = {
    "gpt": ("openai_api_key", "OPENAI_API_KEY"),
    "o1": ("openai_api_key", "OPENAI_API_KEY"),
    "claude": ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    "anthropic/": ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    "gemini": ("gemini_api_key", "GEMINI_API_KEY"),
}


def _cloud_key_missing(model: str) -> bool:
    s = get_settings()
    for prefix, (field, env) in _CLOUD_KEYS.items():
        if model.startswith(prefix):
            return not (getattr(s, field, "") or os.environ.get(env))
    return False


def _call(model: str, prompt: str, max_tokens: int, timeout: int) -> str:
    import litellm

    s = get_settings()
    local = model.startswith("ollama")
    messages = [{"role": "user", "content": prompt}]

    def ask(**extra) -> str:
        resp = litellm.completion(model=model, messages=messages, timeout=timeout, max_tokens=max_tokens, **extra)
        return (resp["choices"][0]["message"]["content"] or "").strip()

    if local:
        try:
            # Thinking models (qwen3...) otherwise spend the whole token budget thinking and reply with "".
            text = ask(api_base=s.ollama_api_base, think=False)
        except Exception:
            text = ask(api_base=s.ollama_api_base)  # a model that rejects the flag
    else:
        text = ask()
    if not text:
        raise RuntimeError(f"{model} returned an empty reply.")
    return text


def _local_fallback_model() -> str:
    """The Settings fallback, else the first model Ollama reports as installed ("" if unreachable)."""
    s = get_settings()
    if s.llm_fallback_model:
        return s.llm_fallback_model
    try:
        import httpx

        models = httpx.get(f"{s.ollama_api_base}/api/tags", timeout=2).json().get("models", [])
        return f"ollama/{models[0]['name']}" if models else ""
    except Exception:
        return ""


def complete_with_provider(prompt: str, *, max_tokens: int = 200, timeout: int = 60) -> tuple[str, str]:
    """Like `complete`, but also returns which model answered. Chain: the model chosen in
    Settings (skipped if it's a cloud model with no key), then the local Ollama fallback.
    """
    s = get_settings()
    models = [m for m in (s.llm_model, _local_fallback_model()) if m]
    seen: set[str] = set()
    attempts = []
    for model in models:
        if model in seen or _cloud_key_missing(model):
            continue
        seen.add(model)
        attempts.append((model, lambda m=model: _call(m, prompt, max_tokens, timeout)))
    if not attempts:
        raise RuntimeError("No AI model selected. Pick one in Settings.")
    text, model = run_chain("text", attempts)
    return text, model


def complete(prompt: str, *, max_tokens: int = 200, timeout: int = 60) -> str:
    """One chat completion via the provider chain. Raises if every provider fails."""
    return complete_with_provider(prompt, max_tokens=max_tokens, timeout=timeout)[0]


def extract_json(raw: str):
    """First JSON object or array inside an LLM reply (models wrap it in prose or code fences). Raises ValueError."""
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = raw.find(opener), raw.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except ValueError:
                continue
    raise ValueError("No JSON found in the model reply.")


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
