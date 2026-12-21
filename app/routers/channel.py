"""Connect + manage a YouTube channel via JSON API + browser OAuth callback."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.crypto import encrypt
from app.auth.deps import get_current_user
from app.auth.google_oauth import _oauth_done_html, build_flow
from app.config import get_settings
from app.content_tags import VIDEO_TAGS
from app.database import get_db
from app.models import User, YouTubeChannel, YouTubeVideo
from app.serializers import comment_to_dict, video_to_dict
from app.tasks import task_sync_youtube_channel
from app.worker import enqueue
from app.youtube.service import CHANNEL_SCOPES

router = APIRouter(tags=["channel"])


class TagPayload(BaseModel):
    content_tag: str


def _tag_breakdown(videos: list[YouTubeVideo]) -> list[dict]:
    groups: dict[str, dict] = defaultdict(lambda: {"count": 0, "views": 0, "likes": 0, "comments": 0})
    for v in videos:
        g = groups[v.content_tag or "untagged"]
        g["count"] += 1
        g["views"] += v.view_count
        g["likes"] += v.like_count
        g["comments"] += v.comment_count
    rows = [
        {
            "tag": tag,
            "count": g["count"],
            "avg_views": g["views"] // g["count"],
            "avg_likes": g["likes"] // g["count"],
            "avg_comments": g["comments"] // g["count"],
        }
        for tag, g in groups.items()
        if g["count"]
    ]
    rows.sort(key=lambda r: r["avg_views"], reverse=True)
    return rows


def _channel_summary(videos: list[YouTubeVideo], breakdown: list[dict]) -> dict:
    total_views = sum(v.view_count for v in videos)
    total_likes = sum(v.like_count for v in videos)
    total_comments = sum(v.comment_count for v in videos)
    count = len(videos)
    engagement_rate = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views else 0.0
    avg_views = total_views // count if count else 0
    max_tag_views = max((r["avg_views"] for r in breakdown), default=0)

    daily_totals: dict[str, int] = defaultdict(int)
    for v in videos:
        for snap in v.snapshots:
            daily_totals[snap.snapshot_date.isoformat()] += snap.view_count
    trend = [{"date": d, "views": daily_totals[d]} for d in sorted(daily_totals.keys())[-14:]]
    top_video = max(videos, key=lambda v: v.view_count, default=None)

    return {
        "video_count": count,
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "avg_views": avg_views,
        "engagement_rate": engagement_rate,
        "max_tag_views": max_tag_views,
        "shorts_count": sum(1 for v in videos if 0 < v.duration_seconds <= 60),
        "long_count": sum(1 for v in videos if v.duration_seconds > 60),
        "top_video": video_to_dict(top_video) if top_video else None,
        "trend": trend,
    }


@router.get("/api/channel")
def channel_home(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    items = []
    for c in channels:
        breakdown = _tag_breakdown(c.videos)
        summary = _channel_summary(c.videos, breakdown)
        videos_sorted = sorted(c.videos, key=lambda v: v.published_at or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
        items.append(
            {
                "id": c.id,
                "channel_id": c.channel_id,
                "channel_title": c.channel_title,
                "summary": summary,
                "breakdown": breakdown,
                "videos": [video_to_dict(v) for v in videos_sorted],
            }
        )
    return {"channels": items, "tags": VIDEO_TAGS}


@router.get("/channel/connect")
def connect_channel(request: Request, user: User = Depends(get_current_user)):
    s = get_settings()
    if not s.google_client_id or not s.google_client_secret:
        raise HTTPException(status_code=400, detail="Configure Google Client ID and Client Secret in Setup & Settings first.")
    flow = build_flow(CHANNEL_SCOPES)
    auth_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    request.session["channel_oauth_state"] = state
    return RedirectResponse(auth_url)


@router.get("/channel/callback")
def channel_callback(
    request: Request, code: str, state: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if state != request.session.get("channel_oauth_state"):
        return _oauth_done_html("Invalid OAuth state", "Please try connecting your channel again from Creator Studio.")

    flow = build_flow(CHANNEL_SCOPES, state=state)
    flow.fetch_token(code=code)
    creds = flow.credentials

    placeholder_channel_id = f"pending-{user.id}-{int(dt.datetime.now().timestamp())}"
    channel = YouTubeChannel(
        owner_id=user.id,
        channel_id=placeholder_channel_id,
        channel_title="(syncing...)",
        access_token_enc=encrypt(creds.token),
        refresh_token_enc=encrypt(creds.refresh_token or ""),
        token_expiry=creds.expiry.replace(tzinfo=dt.timezone.utc) if creds.expiry else None,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    request.session.pop("channel_oauth_state", None)
    enqueue(task_sync_youtube_channel, channel.id)
    return _oauth_done_html("YouTube channel connected", "Sync started. Return to Creator Studio to view your videos.")


@router.post("/api/channel/{channel_db_id}/sync")
def sync_channel(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channel = db.get(YouTubeChannel, channel_db_id)
    if channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404)
    enqueue(task_sync_youtube_channel, channel.id)
    return {"ok": True}


def _owned_video(db: Session, user: User, video_db_id: int) -> YouTubeVideo:
    video = db.get(YouTubeVideo, video_db_id)
    if video is None or video.channel.owner_id != user.id:
        raise HTTPException(status_code=404)
    return video


@router.post("/api/channel/videos/{video_db_id}/tag")
def set_video_tag(
    video_db_id: int,
    payload: TagPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    video = _owned_video(db, user, video_db_id)
    video.content_tag = payload.content_tag if payload.content_tag in VIDEO_TAGS and payload.content_tag != "untagged" else ""
    db.commit()
    return {"ok": True, "content_tag": video.content_tag or "untagged"}


@router.get("/api/channel/videos/{video_db_id}/comments")
def video_comments(video_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    video = _owned_video(db, user, video_db_id)
    comments = sorted(video.comments, key=lambda c: c.like_count, reverse=True)
    return {"video": video_to_dict(video), "comments": [comment_to_dict(c) for c in comments]}
