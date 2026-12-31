"""Growth strategy agent: a standing researcher separate from the render pipeline.

Onboarding answers live in ChannelStrategy; ideas live in ContentIdea, so the agent's memory
is plain DB rows. Ideas combine three evidence pools — competitor channels, the existing
/api/trends niche results, and the channel's own analysis — and every idea keeps the label of
the pool that backs it. Rejected and made ideas are never offered again, and human decisions
plus the pipeline's Learn-stage lessons are fed back into the next ranking prompt.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import news
from app.channel_analysis import analyze_channel_profile, get_channel_focus_topics
from app.database import SessionLocal
from app.date_filters import as_utc
from app.jobs import track_job
from app.llm import complete, extract_json
from app.tasks import _ActiveTaskRegistry
from app.models import ChannelStrategy, ContentAsset, ContentIdea, PipelineRun, User, YouTubeChannel
from app.youtube.service import YouTubeService

logger = logging.getLogger(__name__)

EVIDENCE_LABELS = ("competitor-backed", "trend-backed", "own-channel-backed", "news-backed")
MAX_COMPETITORS = 5
_SCAN_TTL_SECONDS = 6 * 3600  # competitor stats barely move within hours; keeps quota use tiny
_SCAN_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_refreshing = _ActiveTaskRegistry()


def is_idea_refresh_active(channel_db_id: int) -> bool:
    return _refreshing.is_active(channel_db_id)


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def get_competitors(strategy: ChannelStrategy | None) -> list[dict]:
    try:
        return list(json.loads(strategy.competitors or "[]")) if strategy else []
    except ValueError:
        return []


def get_strategy(db: Session, channel_id: int) -> ChannelStrategy | None:
    return db.execute(select(ChannelStrategy).where(ChannelStrategy.channel_id == channel_id)).scalar_one_or_none()


def save_strategy(
    db: Session,
    channel: YouTubeChannel,
    *,
    audience: str,
    goals: str,
    voice_tone: str,
    boundaries: str,
    competitor_refs: list[str],
    niches: list[str] | None = None,
    news_feeds: list[str] | None = None,
) -> ChannelStrategy:
    """Create or update the channel's onboarding answers. Competitor refs (`UC...` id, `@handle` or URL) are
    resolved to real channels; ones already stored by id are kept without another API call."""
    refs = [r.strip() for r in competitor_refs if r and r.strip()]
    if len(refs) > MAX_COMPETITORS:
        raise ValueError(f"Add at most {MAX_COMPETITORS} competitor channels.")
    strategy = get_strategy(db, channel.id)
    feeds = [f.strip() for f in news_feeds or [] if f.strip()]
    if len(feeds) > news.MAX_FEEDS or len(niches or []) > news.MAX_NICHES:
        raise ValueError(f"Choose at most {news.MAX_NICHES} niches and {news.MAX_FEEDS} news feeds.")
    if any(not f.lower().startswith(("http://", "https://")) for f in feeds):
        raise ValueError("A news feed must be a link that starts with https://.")
    if any(n not in news.NICHES for n in niches or []):
        raise ValueError("Unknown niche.")
    known = {c["id"]: c for c in get_competitors(strategy)}
    resolved: list[dict] = []
    svc = None
    for ref in refs:
        if ref in known:
            resolved.append(known[ref])
            continue
        svc = svc or YouTubeService(channel, db)
        found = svc.resolve_channel(ref)
        if not found:
            raise ValueError(f"Could not find a YouTube channel for '{ref}'.")
        if found["id"] not in {r["id"] for r in resolved}:
            resolved.append(found)
    if strategy is None:
        strategy = ChannelStrategy(channel_id=channel.id)
        db.add(strategy)
    strategy.audience = audience.strip()
    strategy.goals = goals.strip()
    strategy.voice_tone = voice_tone.strip()
    strategy.boundaries = boundaries.strip()
    strategy.competitors = json.dumps(resolved)
    if niches is not None:
        strategy.niches = json.dumps(niches)
    if news_feeds is not None:
        strategy.news_feeds = json.dumps(feeds)
    db.commit()
    db.refresh(strategy)
    return strategy


def strategy_to_dict(strategy: ChannelStrategy | None) -> dict | None:
    if strategy is None:
        return None
    return {
        "audience": strategy.audience,
        "goals": strategy.goals,
        "voice_tone": strategy.voice_tone,
        "boundaries": strategy.boundaries,
        "competitors": get_competitors(strategy),
        "niches": news.saved(strategy.niches),
        "news_feeds": news.saved(strategy.news_feeds),
        "ideas_refreshed_at": strategy.ideas_refreshed_at.isoformat() if strategy.ideas_refreshed_at else None,
    }


# ---------------------------------------------------------------- competitor scan

def top_by_velocity(videos: list[dict], n: int = 6, now: dt.datetime | None = None) -> list[dict]:
    """Best recent videos ranked by views per day, so a fresh hit beats an old one with more lifetime views."""
    ref = now or dt.datetime.now(dt.timezone.utc)
    ranked = []
    for v in videos:
        published = as_utc(dt.datetime.fromisoformat(v["published_at"].replace("Z", "+00:00"))) if v.get("published_at") else None
        age_days = max(((ref - published).total_seconds() / 86400) if published else 30, 1.0)
        ranked.append(
            {
                "video_id": v["video_id"],
                "title": v["title"],
                "view_count": v["view_count"],
                "views_per_day": round(v["view_count"] / age_days),
                "watch_url": v.get("watch_url", ""),
                "published_at": v.get("published_at", ""),
            }
        )
    return sorted(ranked, key=lambda r: r["views_per_day"], reverse=True)[:n]


def heuristic_patterns(titles: list[str]) -> dict[str, list[str]]:
    """What can be counted from titles alone; used when no LLM is reachable."""
    if not titles:
        return {"title_patterns": [], "hook_phrasing": [], "packaging_notes": []}
    pct = lambda hits: round(100 * hits / len(titles))  # noqa: E731
    patterns = []
    for label, test in (
        ("contain a number", lambda t: bool(re.search(r"\d", t))),
        ("are phrased as a question", lambda t: "?" in t or t.lower().startswith(("how", "why", "what", "is ", "can "))),
        ("use brackets or parentheses", lambda t: bool(re.search(r"[\[(]", t))),
        ("have an ALL-CAPS word", lambda t: bool(re.search(r"\b[A-Z]{3,}\b", t))),
    ):
        hits = sum(1 for t in titles if test(t))
        if hits:
            patterns.append(f"{pct(hits)}% of top competitor titles {label}")
    openers = Counter(" ".join(t.lower().split()[:2]) for t in titles if len(t.split()) >= 2)
    hooks = [f'Opens with "{o}" ({c}x)' for o, c in openers.most_common(3) if c > 1]
    lengths = sorted(len(t) for t in titles)
    return {
        "title_patterns": patterns,
        "hook_phrasing": hooks,
        "packaging_notes": [f"Median title length {lengths[len(lengths) // 2]} characters."],
    }


def _extract_patterns(comps: list[dict]) -> tuple[dict[str, list[str]], str]:
    titles = [v["title"] for c in comps for v in c["top_videos"]]
    fallback = heuristic_patterns(titles)
    if not titles:
        return fallback, "heuristic"
    listing = "\n".join(f"- {v['title']} ({v['views_per_day']} views/day)" for c in comps for v in c["top_videos"])
    try:
        data = extract_json(
            complete(
                "These are the top-performing recent YouTube videos from competitor channels. From the TITLES only "
                "(you cannot see thumbnails), extract what they have in common. Reply with only JSON: "
                '{"title_patterns": [..], "hook_phrasing": [..], "packaging_notes": [..]} — each a list of up to 4 '
                "short strings; packaging_notes covers on-thumbnail text cues implied by the titles (numbers, caps, brackets, emoji)."
                f"\n\n{listing}",
                max_tokens=500, timeout=90,
            )
        )
        cleaned = {k: [str(x)[:160] for x in data.get(k, [])][:4] for k in fallback}
        return (cleaned, "ai") if any(cleaned.values()) else (fallback, "heuristic")
    except Exception:
        logger.info("competitor_pattern_llm_unavailable", exc_info=True)
        return fallback, "heuristic"


def scan_competitors(db: Session, channel: YouTubeChannel, strategy: ChannelStrategy | None, *, refresh: bool = False) -> dict[str, Any]:
    comps = get_competitors(strategy)
    if not comps:
        return {"competitors": [], "patterns": heuristic_patterns([]), "patterns_source": "none", "cached": False}
    key = (channel.id, tuple(sorted(c["id"] for c in comps)))
    hit = _SCAN_CACHE.get(key)
    if not refresh and hit is not None and time.monotonic() - hit[0] < _SCAN_TTL_SECONDS:
        return {**hit[1], "cached": True}
    svc = YouTubeService(channel, db)
    scanned = []
    for c in comps:
        try:
            videos = svc.fetch_recent_channel_videos(c["id"])
        except Exception:
            logger.warning("competitor_fetch_failed", extra={"competitor": c["id"]}, exc_info=True)
            videos = []
        scanned.append({"id": c["id"], "title": c.get("title", ""), "top_videos": top_by_velocity(videos)})
    patterns, source = _extract_patterns(scanned)
    result = {
        "competitors": scanned,
        "patterns": patterns,
        "patterns_source": source,
        "scanned_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    _SCAN_CACHE[key] = (time.monotonic(), result)
    return {**result, "cached": False}


# ---------------------------------------------------------------- memory + feedback loop

def what_worked_context(db: Session, channel: YouTubeChannel) -> str:
    """"What has worked for this creator": human idea decisions plus Learn-stage lessons."""
    def titles(*statuses: str) -> list[str]:
        rows = db.execute(
            select(ContentIdea.title)
            .where(ContentIdea.channel_id == channel.id, ContentIdea.status.in_(statuses))
            .order_by(ContentIdea.decided_at.desc().nullslast(), ContentIdea.id.desc())
            .limit(6)
        ).scalars()
        return list(rows)

    lines = []
    if liked := titles("approved", "made"):
        lines.append("Ideas the creator approved: " + "; ".join(liked))
    if disliked := titles("rejected"):
        lines.append("Ideas the creator rejected (avoid similar): " + "; ".join(disliked))
    runs = db.execute(
        select(PipelineRun, ContentAsset.title)
        .join(ContentAsset, ContentAsset.id == PipelineRun.asset_id)
        .where(PipelineRun.owner_id == channel.owner_id, PipelineRun.lesson != "")
        .order_by(PipelineRun.updated_at.desc())
        .limit(5)
    ).all()
    for run, title in runs:
        lines.append(f"Published \"{title}\" ({run.performance or 'unrated'} vs channel average): {run.lesson}")
    return "\n".join(lines)


def strategy_context(db: Session, channel: YouTubeChannel) -> str:
    """Everything an agent prompt should know about this creator, as text."""
    strat = get_strategy(db, channel.id)
    lines = []
    if strat:
        for label, value in (("Audience", strat.audience), ("Goals", strat.goals), ("Voice and tone", strat.voice_tone),
                             ("Boundaries — never cover or imitate", strat.boundaries)):
            if value:
                lines.append(f"{label}: {value}")
    if strat and (chosen := [news.NICHES[n][0] for n in news.saved(strat.niches) if n in news.NICHES]):
        lines.append("Niches: " + ", ".join(chosen))
    if focus := get_channel_focus_topics(channel):
        lines.append("Niche focus topics: " + ", ".join(focus[:10]))
    if worked := what_worked_context(db, channel):
        lines.append("What has worked for this creator:\n" + worked)
    return "\n".join(lines)


def list_ideas(db: Session, channel_id: int, *, limit: int = 10, statuses: tuple[str, ...] = ("suggested", "approved")) -> list[ContentIdea]:
    """Ranked ideas. The status filter is the 'never re-suggest' rule: rejected and made ideas never come back."""
    return list(
        db.execute(
            select(ContentIdea)
            .where(ContentIdea.channel_id == channel_id, ContentIdea.status.in_(statuses))
            .order_by(ContentIdea.score.desc(), ContentIdea.id.desc())
            .limit(limit)
        ).scalars()
    )


def decide_idea(db: Session, idea: ContentIdea, status: str) -> ContentIdea:
    if status not in ("approved", "rejected"):
        raise ValueError("Decision must be 'approved' or 'rejected'.")
    if idea.status == "made":
        raise ValueError("This idea already became a video.")
    idea.status = status
    idea.decided_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    return idea


def idea_to_dict(idea: ContentIdea) -> dict:
    return {
        "id": idea.id,
        "title": idea.title,
        "evidence_label": idea.evidence_label,
        "evidence_detail": idea.evidence_detail,
        "score": idea.score,
        "status": idea.status,
        "asset_id": idea.asset_id,
        "created_at": idea.created_at.isoformat() if idea.created_at else None,
    }


# ---------------------------------------------------------------- idea generation

def _own_pool(channel: YouTubeChannel) -> dict[str, Any]:
    profile = analyze_channel_profile(channel)
    top = sorted(channel.videos or [], key=lambda v: v.view_count, reverse=True)[:5]
    return {
        "top_videos": [{"title": v.title, "views": v.view_count} for v in top],
        "keywords_missing_from_videos": profile["missing_from_videos"][:6],
        "suggested_keywords": profile["suggested_keywords"][:6],
    }


def _trend_pool(db: Session, user: User, region: str) -> list[dict]:
    """Niche trend results from the existing /api/trends endpoint (same cache, same focus-topics query)."""
    from app.routers.trends import discover_trends

    try:
        resp = discover_trends(mode="niche", q="", kind="all", order="viewCount", region=region, refresh=False,
                               page=1, page_size=48, user=user, db=db)
    except Exception:
        logger.warning("idea_trend_pool_failed", exc_info=True)
        return []
    return [{"title": v["title"], "views": v["view_count"], "channel": v["channel_title"]} for v in resp.get("items", [])[:12]]


def _fallback_ideas(scan: dict, trends: list[dict], own: dict, limit: int, headlines: list[dict] = ()) -> list[dict]:
    """No-LLM ideas straight from the evidence, so the agent still works with Ollama down."""
    comp = [(c["title"], v) for c in scan.get("competitors", []) for v in c["top_videos"][:2]]
    pools = [
        [(f"Your take on: {v['title']}", "competitor-backed", f"{ct} gets {v['views_per_day']:,} views/day on this") for ct, v in comp],
        [(f"{t['title']} — what it means for your audience", "trend-backed", f"Trending in your niche: {t['views']:,} views") for t in trends],
        [(f"Follow-up to your top video: {v['title']}", "own-channel-backed", f"Your own video has {v['views']:,} views")
         for v in own["top_videos"][:3]]
        + [(f"{kw}: a beginner's guide", "own-channel-backed", "A channel keyword none of your videos cover yet")
           for kw in own["keywords_missing_from_videos"][:3]],
        [(f"{n['title']}: what it means for you", "news-backed", f"In the news now{': ' + n['source'] if n['source'] else ''}") for n in headlines],
    ]
    out: list[dict] = []
    for rank in range(limit):
        for pool in pools:
            if rank < len(pool) and len(out) < limit:
                title, label, detail = pool[rank]
                out.append({"title": title, "evidence_label": label, "evidence_detail": detail})
    return [{**idea, "score": 90 - i * 5} for i, idea in enumerate(out)]


def _ai_ideas(context: str, scan: dict, trends: list[dict], own: dict, avoid: list[str], limit: int, headlines: list[dict] = ()) -> list[dict]:
    prompt = (
        f"You are a YouTube growth strategist. Propose up to {limit} video ideas for this creator, ranked best first.\n\n"
        f"{context or '(creator has not completed onboarding)'}\n\n"
        f"EVIDENCE 1 — competitor patterns: {json.dumps(scan.get('patterns', {}))}\n"
        f"Competitor top videos: {json.dumps([(c['title'], [v['title'] for v in c['top_videos'][:3]]) for c in scan.get('competitors', [])])}\n"
        f"EVIDENCE 2 — trending in the niche now: {json.dumps(trends[:10])}\n"
        f"EVIDENCE 3 — the creator's own channel: {json.dumps(own)}\n"
        f"EVIDENCE 4 — news of this week in the creator's niches: {json.dumps([n['title'] for n in headlines])}\n\n"
        f"Never suggest these (already used or rejected): {json.dumps(avoid[:40])}\n\n"
        'Reply with only a JSON array of {"title": str (<=90 chars, a real video title), "evidence_label": one of '
        '"competitor-backed" | "trend-backed" | "own-channel-backed" | "news-backed", "evidence_detail": str naming the specific '
        'evidence above that backs it, "angle": one sentence with a fresh angle this creator can take, "score": 0-100}. Only use a label whose evidence section above is non-empty.'
    )
    return extract_json(complete(prompt, max_tokens=1100, timeout=150))


def _valid_ideas(raw: list, scan: dict, trends: list, own: dict, boundaries: str, limit: int, headlines: list[dict] = ()) -> list[dict]:
    has = {
        "competitor-backed": any(c["top_videos"] for c in scan.get("competitors", [])),
        "trend-backed": bool(trends),
        "own-channel-backed": bool(own["top_videos"] or own["keywords_missing_from_videos"]),
        "news-backed": bool(headlines),
    }
    banned = [b.strip().lower() for b in re.split(r"[,;\n]+", boundaries or "") if b.strip()]
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()[:255]
        label = item.get("evidence_label")
        if not title or label not in has or not has[label] or any(b in title.lower() for b in banned):
            continue
        try:
            score = max(0, min(100, int(item.get("score", 0))))
        except (TypeError, ValueError):
            score = 0
        detail, angle = str(item.get("evidence_detail", ""))[:500], str(item.get("angle") or "").strip()[:300]
        out.append({"title": title, "evidence_label": label, "evidence_detail": f"{detail} Angle: {angle}" if angle else detail, "score": score})
    return out[:limit]


def generate_ideas(db: Session, channel: YouTubeChannel, user: User, *, limit: int = 10, region: str = "IN", refresh_scan: bool = False) -> list[ContentIdea]:
    """One ranking pass: gather the three evidence pools, rank with the LLM (heuristic fallback), store new
    ideas, and return the channel's current ranked open ideas."""
    strategy = get_strategy(db, channel.id)
    try:
        scan = scan_competitors(db, channel, strategy, refresh=refresh_scan)
    except Exception:
        logger.warning("idea_competitor_scan_failed", exc_info=True)
        scan = {"competitors": [], "patterns": {}}
    trends = _trend_pool(db, user, region)
    own = _own_pool(channel)
    headlines = news.headlines(strategy)

    existing = db.execute(select(ContentIdea.title, ContentIdea.title_key, ContentIdea.status).where(ContentIdea.channel_id == channel.id)).all()
    known_keys = {k for _t, k, _s in existing}
    avoid = [t for t, _k, s in existing if s in ("rejected", "made")]
    boundaries = strategy.boundaries if strategy else ""

    try:
        ranked = _valid_ideas(_ai_ideas(strategy_context(db, channel), scan, trends, own, avoid, limit, headlines), scan, trends, own, boundaries, limit, headlines)
    except Exception:
        logger.info("idea_ranking_llm_unavailable", exc_info=True)
        ranked = []
    if not ranked:
        ranked = _valid_ideas(_fallback_ideas(scan, trends, own, limit, headlines), scan, trends, own, boundaries, limit, headlines)

    for idea in ranked:
        key = title_key(idea["title"])
        if not key or key in known_keys:  # includes rejected and made ideas: never re-suggested
            continue
        known_keys.add(key)
        db.add(ContentIdea(channel_id=channel.id, title_key=key, **idea))
    if strategy is not None:
        strategy.ideas_refreshed_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    return list_ideas(db, channel.id, limit=limit)


# ---------------------------------------------------------------- background entry point

def task_refresh_ideas(channel_db_id: int) -> None:
    """Scheduled idea re-ranking for one channel (see scheduler.run_due_idea_generation)."""
    if not _refreshing.start(channel_db_id):
        return
    db = SessionLocal()
    try:
        with track_job(db, task_name="refresh_ideas", related_kind="youtube_channel", related_id=channel_db_id):
            channel = db.get(YouTubeChannel, channel_db_id)
            user = db.get(User, channel.owner_id) if channel else None
            if channel is None or user is None:
                return
            strategy = get_strategy(db, channel.id)
            try:
                generate_ideas(db, channel, user)
            except Exception:
                # Stamp on failure too, so a broken refresh retries at the next interval, not every 30 seconds.
                db.rollback()
                if strategy is not None:
                    strategy.ideas_refreshed_at = dt.datetime.now(dt.timezone.utc)
                    db.commit()
                raise
    finally:
        db.close()
        _refreshing.finish(channel_db_id)
