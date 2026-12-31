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


def _context_size(prompt: str, max_tokens: int) -> int:
    """Ollama silently drops the start of a prompt that does not fit, so ask for enough room. Hindi and Gujarati
    need about one token per letter, English about one per 3.5. Steps of two keep Ollama from reloading the model
    for every call."""
    foreign = sum(ord(ch) > 0x2FF for ch in prompt)
    need = foreign + (len(prompt) - foreign) / 3.5 + max_tokens + 200
    size = 4096
    while size < need and size < 32768:
        size *= 2
    return size


def _call(model: str, prompt: str, max_tokens: int, timeout: int) -> str:
    import litellm

    s = get_settings()
    local = model.startswith("ollama")
    messages = [{"role": "user", "content": prompt}]

    def ask(**extra) -> str:
        resp = litellm.completion(model=model, messages=messages, timeout=timeout, max_tokens=max_tokens, **extra)
        return (resp["choices"][0]["message"]["content"] or "").strip()

    if local:
        extra_ctx = {"num_ctx": _context_size(prompt, max_tokens)}
        try:
            # Thinking models (qwen3...) otherwise spend the whole token budget thinking and reply with "".
            text = ask(api_base=s.ollama_api_base, think=False, **extra_ctx)
        except Exception:
            text = ask(api_base=s.ollama_api_base, **extra_ctx)  # a model that rejects the flag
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


def condense(text: str, limit: int = 12000) -> str:
    """`text` as it is when it fits, else AI notes of every part of it, so the end of a long video counts too.
    Raises like `complete` when no model answers."""
    if len(text) <= limit:
        return text
    words, parts, size = text.split(), [[]], 0
    for word in words:
        if size > limit - 2000:
            parts.append([])
            size = 0
        parts[-1].append(word)
        size += len(word) + 1
    share = max(60, limit // 8 // len(parts))
    notes = [
        complete(f"Note every fact, step, example and number of this part of a video transcript, in order, in at most {share} "
                 f"words and in its own language. Plain sentences, nothing added.\n\n{' '.join(part)}",
                 max_tokens=min(3000, share * 4), timeout=300)
        for part in parts
    ]
    return "\n".join(notes)


def classify_video_tags(videos: dict[str, str]) -> dict[str, str]:
    """{video id: "title | description"} -> {video id: tag}, 25 videos per AI call. Videos the model skips or
    mislabels are left out; a model that can't be reached is not asked again until the next sync."""
    tags: dict[str, str] = {}
    if not get_settings().llm_model:
        return tags
    items = list(videos.items())
    for start in range(0, len(items), 25):
        batch = items[start : start + 25]
        try:
            found = extract_json(complete(
                f"Put each numbered YouTube video into exactly one of these categories: {', '.join(_OPTIONS)}.\n"
                'Reply with only JSON: {"1": "category", "2": "category"}.\n\n'
                + "\n".join(f"{n}. {text}" for n, (_id, text) in enumerate(batch, 1)),
                max_tokens=20 * len(batch) + 40, timeout=120,
            ))
        except Exception:
            logger.warning("video_tagging_failed", exc_info=True)
            break
        if isinstance(found, dict):
            for n, (video_id, _text) in enumerate(batch, 1):
                tag = str(found.get(str(n), "")).strip().lower()
                if tag in _OPTIONS:
                    tags[video_id] = tag
    return tags
