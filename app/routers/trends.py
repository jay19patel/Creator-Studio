"""Discover trending YouTube videos/Shorts and search YouTube with quota-friendly caching."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.channel_analysis import get_combined_focus_topics
from app.database import get_db
from app.models import User, YouTubeChannel
from app.pagination import paginate_items
from app.youtube.service import YouTubePermissionError, YouTubeService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trends", tags=["trends"])

_CACHE_TTL_SECONDS = 600  # 10 minutes — protects YouTube search().list quota (100 units/call)
_TRENDS_CACHE: dict[tuple[str, ...], tuple[float, list[dict[str, Any]]]] = {}


class SaveTrendIdeaPayload(BaseModel):
    title: str
    summary: str = ""
    source_url: str
    category: str = "tech"


def _primary_channel(db: Session, user: User) -> YouTubeChannel | None:
    return (
        db.execute(
            select(YouTubeChannel)
            .where(YouTubeChannel.owner_id == user.id)
            .order_by(YouTubeChannel.connected_at.asc(), YouTubeChannel.id.asc())
        )
        .scalars()
        .first()
    )


def _filter_by_kind(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    if kind == "short":
        return [item for item in items if item.get("is_short")]
    if kind == "long":
        return [item for item in items if not item.get("is_short")]
    return items


@router.get("")
def discover_trends(
    mode: str = Query("trending"),
    q: str = Query(""),
    kind: str = Query("all"),
    order: str = Query("viewCount"),
    region: str = Query("IN"),
    refresh: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(12, ge=1, le=48),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Fetch trending YouTube videos/Shorts or search results using the linked channel's API access."""
    channel = _primary_channel(db, user)
    if channel is None:
        return {
            "connected": False,
            "mode": mode,
            "cached": False,
            "items": [],
            "items_page": paginate_items([], page=page, page_size=page_size),
        }

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    focus_topics = get_combined_focus_topics(channels)

    if mode == "search":
        active_mode = "search"
    elif mode == "trending":
        active_mode = "trending"
    else:
        active_mode = "niche"
    query_text = q.strip()
    active_kind = kind if kind in ("all", "short", "long") else "all"
    active_region = (region or "IN").upper()
    active_order = order if order in ("viewCount", "relevance", "date", "rating") else "viewCount"

    effective_query = query_text
    if active_mode == "niche":
        top_terms = [t.strip() for t in focus_topics[:4] if t.strip()]
        if top_terms:
            effective_query = " | ".join(f'"{t}"' if " " in t else t for t in top_terms)
        else:
            # Fall back to general trending when no topics exist yet.
            active_mode = "trending"

    if active_mode == "search" and not query_text:
        return {
            "connected": True,
            "mode": active_mode,
            "cached": False,
            "needs_query": True,
            "focus_topics": focus_topics,
            "items": [],
            "items_page": paginate_items([], page=page, page_size=page_size),
        }

    cache_key = (str(channel.id), active_mode, effective_query.lower(), active_kind, active_order, active_region)
    cached_entry = _TRENDS_CACHE.get(cache_key)
    now_ts = time.monotonic()

    if not refresh and cached_entry is not None and (now_ts - cached_entry[0]) < _CACHE_TTL_SECONDS:
        items = cached_entry[1]
        is_cached = True
    else:
        try:
            svc = YouTubeService(channel, db)
            if active_mode in ("search", "niche"):
                duration = "short" if active_kind == "short" else ("long" if active_kind == "long" else "any")
                raw_items = svc.search_videos(
                    query=effective_query,
                    order=active_order,
                    video_duration=duration,
                    region_code=active_region,
                    max_results=36,
                )
            else:
                raw_items = svc.fetch_trending_videos(region_code=active_region, max_results=36)
            items = _filter_by_kind(raw_items, active_kind)
            if active_order == "viewCount":
                items = sorted(items, key=lambda r: r.get("view_count", 0), reverse=True)
            _TRENDS_CACHE[cache_key] = (now_ts, items)
            is_cached = False
        except YouTubePermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("youtube_trends_fetch_failed", extra={"mode": active_mode, "q": effective_query}, exc_info=True)
            raise HTTPException(status_code=502, detail=f"YouTube fetch failed: {exc}") from exc

    paged = paginate_items(items, page=page, page_size=page_size)
    return {
        "connected": True,
        "mode": active_mode,
        "query": query_text,
        "effective_query": effective_query,
        "kind": active_kind,
        "order": active_order,
        "region": active_region,
        "cached": is_cached,
        "focus_topics": focus_topics,
        "items": paged["items"],
        "items_page": paged,
    }
