"""Free stock footage from Pexels and Pixabay for long videos, with the user's own API key. No key: not used."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx

from app.config import get_settings
from app.job_control import checkpoint
from app.llm import complete, extract_json

logger = logging.getLogger(__name__)

_MAX_BYTES = 150 * 1024 * 1024
_BATCH = 20


def enabled() -> bool:
    s = get_settings()
    return bool(s.pexels_api_key or s.pixabay_api_key)


def search_terms(scenes: list[str]) -> list[str]:
    """Two or three English search words for every scene ("" where the AI gave none)."""
    terms = [""] * len(scenes)
    for start in range(0, len(scenes), _BATCH):
        batch = scenes[start : start + _BATCH]
        checkpoint()
        try:
            data = extract_json(complete(
                "For each numbered line of a video script give 2-3 plain English words to search stock footage that shows it. "
                'Things a camera can film, no names or brands. Reply with only JSON: {"1": "words", "2": "words"}.\n\n'
                + "\n".join(f"{n}. {text}" for n, text in enumerate(batch, 1)),
                max_tokens=25 * len(batch) + 40, timeout=120,
            ))
        except Exception:
            logger.info("stock_terms_unavailable", exc_info=True)
            break
        if isinstance(data, dict):
            for n in range(len(batch)):
                terms[start + n] = str(data.get(str(n + 1)) or "")[:80]
    return terms


def _pexels(term: str, key: str) -> list[str]:
    r = httpx.get("https://api.pexels.com/videos/search", params={"query": term, "orientation": "landscape", "per_page": 8},
                  headers={"Authorization": key}, timeout=20)
    r.raise_for_status()
    links = []
    for video in r.json().get("videos", []):
        files = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4" and 1280 <= (f.get("width") or 0) <= 1920]
        if files:
            links.append(max(files, key=lambda f: f["width"])["link"])
    return links


def _pixabay(term: str, key: str) -> list[str]:
    r = httpx.get("https://pixabay.com/api/videos/", params={"key": key, "q": term, "per_page": 8, "safesearch": "true"}, timeout=20)
    if r.is_error:
        raise RuntimeError(f"Pixabay answered {r.status_code}")  # httpx's own message would log the key in the URL
    return [v["videos"]["medium"]["url"] for v in r.json().get("hits", []) if v.get("videos", {}).get("medium", {}).get("url")]


def fetch(term: str, out: Path, used: set[str]) -> bool:
    """Download a clip for `term` that this video does not show yet. False when there is none."""
    s = get_settings()
    for search, key in ((_pexels, s.pexels_api_key), (_pixabay, s.pixabay_api_key)):
        if not (term and key):
            continue
        try:
            link = next((x for x in search(term, key) if x.startswith("https://") and x not in used), "")
            if not link:
                continue
            size = 0
            with httpx.stream("GET", link, follow_redirects=True, timeout=60) as r, out.open("wb") as f:
                r.raise_for_status()
                for chunk in r.iter_bytes(1 << 20):
                    checkpoint()
                    size += len(chunk)
                    if size > _MAX_BYTES:
                        raise RuntimeError("The clip is too large.")
                    f.write(chunk)
            used.add(link)
            return True
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError) as exc:
            out.unlink(missing_ok=True)
            logger.warning("stock_footage_failed: %s", type(exc).__name__)
    return False
