"""Fresh headlines for a channel's niches: Google News for every chosen niche, plus the user's own RSS/Atom feeds."""

from __future__ import annotations

import json
import logging
import time
from itertools import chain, zip_longest
from urllib.parse import quote_plus

import httpx
from defusedxml import ElementTree

from app.models import ChannelStrategy

logger = logging.getLogger(__name__)

NICHES = {
    "ai": ("AI", "artificial intelligence"), "tech": ("Tech & gadgets", "technology gadgets"),
    "coding": ("Coding", "software development programming"), "stocks": ("Stock market", "Nifty Sensex stock market"),
    "crypto": ("Crypto", "cryptocurrency bitcoin"), "money": ("Personal finance", "personal finance savings India"),
    "business": ("Business & startups", "startups business India"), "science": ("Science & space", "science space discovery"),
    "health": ("Health & fitness", "health fitness"), "gaming": ("Gaming", "video games"),
    "movies": ("Movies & TV", "Bollywood movies web series"), "cricket": ("Cricket", "cricket"),
    "education": ("Education & careers", "education jobs exams India"), "travel": ("Travel", "travel India"),
}
MAX_NICHES, MAX_FEEDS = 6, 5
_PER_FEED, _TOTAL = 6, 20
_MAX_BYTES = 3 * 1024 * 1024
_TTL_S = 1800
_cache: dict[str, tuple[float, list[dict]]] = {}


def saved(raw: str | None) -> list[str]:
    try:
        data = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def feeds_of(strategy: ChannelStrategy | None) -> list[str]:
    if strategy is None:
        return []
    google = [f"https://news.google.com/rss/search?q={quote_plus(NICHES[n][1] + ' when:7d')}&hl=en-IN&gl=IN&ceid=IN:en"
              for n in saved(strategy.niches) if n in NICHES]
    return google + saved(strategy.news_feeds)


def parse(xml: bytes) -> list[dict]:
    """[{"title", "source", "url"}] of an RSS or Atom feed."""
    out = []
    for item in ElementTree.fromstring(xml).iter():
        if str(item.tag).rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        values = {}
        for child in item:
            name = str(child.tag).rsplit("}", 1)[-1]
            values.setdefault(name, " ".join((child.text or child.get("href") or "").split()))
        if values.get("title"):
            out.append({"title": values["title"][:200], "source": values.get("source", "")[:80], "url": values.get("link", "")[:500]})
    return out


def _fetch(url: str) -> list[dict]:
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < _TTL_S:
        return hit[1]
    data = b""
    with httpx.stream("GET", url, follow_redirects=True, timeout=15, headers={"User-Agent": "Mozilla/5.0 (RSS reader)"}) as r:
        r.raise_for_status()
        for block in r.iter_bytes():
            data += block
            if len(data) > _MAX_BYTES:
                raise ValueError("The feed is too large.")
    items = parse(data)[:_PER_FEED]
    _cache[url] = (time.monotonic(), items)
    return items


def headlines(strategy: ChannelStrategy | None) -> list[dict]:
    """The newest headlines, one from each feed in turn. A feed that fails is skipped."""
    found = []
    for url in feeds_of(strategy):
        try:
            found.append(_fetch(url))
        except Exception:
            logger.warning("news_feed_failed", exc_info=True)
    unique = {i["title"].casefold(): i for i in chain.from_iterable(zip_longest(*found)) if i}
    return list(unique.values())[:_TOTAL]
