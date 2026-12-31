"""Growth agent API: channel strategy (onboarding), competitor scan, ideas and niche topic suggestions."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app import news
from app.agents import growth
from app.auth.deps import get_current_user
from app.channel_analysis import get_channel_focus_topics
from app.database import get_db
from app.models import ContentIdea, User, YouTubeChannel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["strategy"])


class StrategyPayload(BaseModel):
    channel_id: int | None = None
    audience: str = ""
    goals: str = ""
    voice_tone: str = ""
    boundaries: str = ""
    competitors: list[str] = []
    niches: list[str] | None = None  # None: leave as it is
    news_feeds: list[str] | None = None


class DecisionPayload(BaseModel):
    status: str  # approved | rejected


class SuggestPayload(BaseModel):
    channel_id: int | None = None
    limit: int = Field(10, ge=5, le=10)
    refresh: bool = False
    region: str = "IN"


def _owned_channel(db: Session, user: User, channel_id: int | None) -> YouTubeChannel:
    query = select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id).order_by(YouTubeChannel.id.asc())
    if channel_id is not None:
        query = query.where(YouTubeChannel.id == channel_id)
    channel = db.execute(query).scalars().first()
    if channel is None:
        raise HTTPException(status_code=400, detail="Connect a YouTube channel in Settings first.")
    return channel


@router.get("/strategy")
def read_strategy(channel_id: int | None = Query(None), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channel = _owned_channel(db, user, channel_id)
    strategy = growth.get_strategy(db, channel.id)
    return {
        "channel": {"id": channel.id, "title": channel.channel_title},
        "strategy": growth.strategy_to_dict(strategy),
        "onboarded": bool(strategy and strategy.audience and strategy.goals),
        "focus_topics": get_channel_focus_topics(channel),
        "niche_options": {key: label for key, (label, _query) in news.NICHES.items()},
    }


@router.put("/strategy")
def write_strategy(payload: StrategyPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channel = _owned_channel(db, user, payload.channel_id)
    try:
        strategy = growth.save_strategy(
            db, channel, audience=payload.audience, goals=payload.goals, voice_tone=payload.voice_tone,
            boundaries=payload.boundaries, competitor_refs=payload.competitors, niches=payload.niches, news_feeds=payload.news_feeds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("strategy_competitor_resolve_failed", exc_info=True)
        raise HTTPException(status_code=502, detail=f"YouTube lookup failed: {exc}") from exc
    return {"strategy": growth.strategy_to_dict(strategy), "onboarded": bool(strategy.audience and strategy.goals)}


@router.get("/strategy/competitors")
def competitor_scan(
    channel_id: int | None = Query(None), refresh: bool = Query(False),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    channel = _owned_channel(db, user, channel_id)
    try:
        return growth.scan_competitors(db, channel, growth.get_strategy(db, channel.id), refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Competitor scan failed: {exc}") from exc


@router.get("/strategy/ideas")
def list_strategy_ideas(
    channel_id: int | None = Query(None), include_closed: bool = Query(False),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    channel = _owned_channel(db, user, channel_id)
    statuses = ("suggested", "approved", "rejected", "made") if include_closed else ("suggested", "approved")
    return {"ideas": [growth.idea_to_dict(i) for i in growth.list_ideas(db, channel.id, limit=50, statuses=statuses)]}


@router.post("/strategy/ideas/{idea_id}/decision")
def decide_strategy_idea(idea_id: int, payload: DecisionPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    idea = db.get(ContentIdea, idea_id)
    channel = db.get(YouTubeChannel, idea.channel_id) if idea else None
    if idea is None or channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Idea not found.")
    try:
        return {"idea": growth.idea_to_dict(growth.decide_idea(db, idea, payload.status))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/trends/suggest-topics")
def suggest_topics(payload: SuggestPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """5-10 ranked, evidence-labelled video topics for the channel's focus niche (set in Channel profile)."""
    channel = _owned_channel(db, user, payload.channel_id)
    ideas = growth.list_ideas(db, channel.id, limit=payload.limit)
    generated = payload.refresh or len(ideas) < 5
    if generated:
        ideas = growth.generate_ideas(db, channel, user, limit=payload.limit, region=payload.region, refresh_scan=payload.refresh)
    return {
        "focus_topics": get_channel_focus_topics(channel),
        "needs_onboarding": growth.get_strategy(db, channel.id) is None,
        "generated": generated,
        "ideas": [growth.idea_to_dict(i) for i in ideas],
    }
