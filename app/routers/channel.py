"""Connect + manage a YouTube channel via JSON API + browser OAuth callback."""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections import defaultdict
from itertools import groupby, pairwise

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.crypto import encrypt
from app.auth.deps import get_current_user
from app.auth.google_oauth import _oauth_done_html, build_flow
from app.config import get_settings
from app.content_tags import VIDEO_TAGS
from app.database import get_db
from app.date_filters import as_utc, get_range_cutoff, is_in_range, normalize_range, range_label, range_options_payload
from app.models import User, VideoStatsSnapshot, YouTubeChannel, YouTubeVideo
from app.pagination import paginate_items
from app.serializers import channel_profile_to_dict, comment_to_dict, video_to_dict
from app.tasks import is_channel_sync_active, task_sync_youtube_channel
from app.worker import enqueue
from app.youtube.service import CHANNEL_SCOPES, SHORT_MAX_SECONDS, YouTubeService, apply_channel_profile_info

logger = logging.getLogger(__name__)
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


def _compute_trend(
    videos: list[YouTubeVideo],
    cutoff: dt.datetime | None,
    db: Session | None = None,
) -> list[dict]:
    """Aggregate daily view snapshots (single SQL query when `db` is provided)."""
    cutoff_date = cutoff.date() if cutoff is not None else None
    if db is not None:
        video_ids = [v.id for v in videos if v.id is not None]
        if not video_ids:
            return []
        stmt = (
            select(VideoStatsSnapshot.snapshot_date, func.sum(VideoStatsSnapshot.view_count))
            .where(VideoStatsSnapshot.video_id.in_(video_ids))
            .group_by(VideoStatsSnapshot.snapshot_date)
            .order_by(VideoStatsSnapshot.snapshot_date.asc())
        )
        if cutoff_date is not None:
            stmt = stmt.where(VideoStatsSnapshot.snapshot_date >= cutoff_date)
        return [{"date": d.isoformat(), "views": int(total or 0)} for d, total in db.execute(stmt).all()]

    daily_totals: dict[str, int] = defaultdict(int)
    for v in videos:
        for snap in v.snapshots:
            if cutoff_date is not None and snap.snapshot_date < cutoff_date:
                continue
            daily_totals[snap.snapshot_date.isoformat()] += snap.view_count
    return [{"date": d, "views": daily_totals[d]} for d in sorted(daily_totals.keys())]


def _new_views(channel_id: int, cutoff: dt.datetime | None, db: Session) -> list[dict]:
    """Views gained between one synced day and the next, for the whole channel.

    `days` is how many days the gain covers: more than 1 when the app was closed and no sync ran in between.
    """
    rows = db.execute(
        select(VideoStatsSnapshot.snapshot_date, VideoStatsSnapshot.video_id, VideoStatsSnapshot.view_count, YouTubeVideo.published_at)
        .join(YouTubeVideo, YouTubeVideo.id == VideoStatsSnapshot.video_id)
        .where(YouTubeVideo.channel_id == channel_id)
        .order_by(VideoStatsSnapshot.snapshot_date)
    ).all()
    gained: dict[dt.date, int] = {}
    seen: dict[int, int] = {}
    previous_day: dt.date | None = None
    for day, group in groupby(rows, key=lambda r: r.snapshot_date):
        gained[day] = 0
        for _day, video_id, views, published_at in group:
            # An old video seen for the first time brings its whole past with it: that is not today's gain.
            is_new = previous_day and published_at and as_utc(published_at).date() >= previous_day
            before = seen.get(video_id, 0 if is_new else views)
            gained[day] += max(0, views - before)  # YouTube sometimes takes views back
            seen[video_id] = views
        previous_day = day
    days = list(gained)
    return [
        {"date": day.isoformat(), "views": gained[day], "days": (day - before).days}
        for before, day in pairwise(days)
        if cutoff is None or day >= cutoff.date()
    ]


def _channel_summary(videos: list[YouTubeVideo], breakdown: list[dict]) -> dict:
    total_views = sum(v.view_count for v in videos)
    total_likes = sum(v.like_count for v in videos)
    total_comments = sum(v.comment_count for v in videos)
    count = len(videos)
    engagement_rate = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views else 0.0
    avg_views = total_views // count if count else 0
    max_tag_views = max((r["avg_views"] for r in breakdown), default=0)

    top_video = max(videos, key=lambda v: v.view_count, default=None)

    return {
        "video_count": count,
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "avg_views": avg_views,
        "engagement_rate": engagement_rate,
        "max_tag_views": max_tag_views,
        "shorts_count": sum(1 for v in videos if 0 < v.duration_seconds <= SHORT_MAX_SECONDS),
        "long_count": sum(1 for v in videos if v.duration_seconds > SHORT_MAX_SECONDS),
        "top_video": video_to_dict(top_video) if top_video else None,
    }


@router.get("/api/channel")
def channel_home(
    range_key: str = Query("all", alias="range"),
    videos_page: int = Query(1, ge=1),
    videos_page_size: int = Query(10, ge=1, le=100),
    tags_page: int = Query(1, ge=1),
    tags_page_size: int = Query(5, ge=1, le=50),
    q: str = Query(""),
    tag: str = Query("all"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return local-DB analytics, paginated tag breakdown, and paginated videos for linked channels."""
    active_range = normalize_range(range_key)
    cutoff = get_range_cutoff(active_range)
    query_text = q.strip().lower()
    tag_filter = tag.strip().lower()
    s = get_settings()

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    items = []
    min_dt = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    for c in channels:
        in_range_videos = [v for v in c.videos if is_in_range(v.published_at, cutoff)]
        breakdown = _tag_breakdown(in_range_videos)
        breakdown_page = paginate_items(breakdown, page=tags_page, page_size=tags_page_size)
        summary = _channel_summary(in_range_videos, breakdown)
        summary["new_views"] = _new_views(c.id, cutoff, db)

        filtered_videos = in_range_videos
        if tag_filter and tag_filter != "all":
            filtered_videos = [v for v in filtered_videos if (v.content_tag or "untagged").lower() == tag_filter]
        if query_text:
            filtered_videos = [v for v in filtered_videos if query_text in (v.title or "").lower()]

        videos_sorted = sorted(filtered_videos, key=lambda v: as_utc(v.published_at) or min_dt, reverse=True)
        videos_paged = paginate_items(
            [video_to_dict(v) for v in videos_sorted],
            page=videos_page,
            page_size=videos_page_size,
        )
        profile = channel_profile_to_dict(c)
        profile["is_syncing"] = profile["is_syncing"] or is_channel_sync_active(c.id)
        items.append(
            {
                **profile,
                "sync_interval_minutes": s.sync_interval_minutes,
                "summary": summary,
                "breakdown": breakdown_page["items"],
                "breakdown_page": breakdown_page,
                "videos": videos_paged["items"],
                "videos_page": videos_paged,
            }
        )
    return {
        "channels": items,
        "tags": VIDEO_TAGS,
        "range": active_range,
        "range_label": range_label(active_range),
        "range_options": range_options_payload(),
        "sync_interval_minutes": s.sync_interval_minutes,
    }


@router.get("/channel/connect")
def connect_channel(request: Request, user: User = Depends(get_current_user)):
    s = get_settings()
    if not s.google_client_id or not s.google_client_secret:
        raise HTTPException(status_code=400, detail="Configure Google Client ID and Client Secret in Setup & Settings first.")
    flow = build_flow(CHANNEL_SCOPES)
    auth_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    request.session["channel_oauth_state"] = state
    request.session["channel_code_verifier"] = flow.code_verifier
    return RedirectResponse(auth_url)


@router.get("/channel/callback")
def channel_callback(
    request: Request, code: str = "", state: str = "", error: str = "",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if state != request.session.get("channel_oauth_state"):
        return _oauth_done_html("Invalid OAuth state", "Please try connecting your channel again from Creator Studio.")

    if error or not code:
        return _oauth_done_html("Channel not connected", "Google access was not allowed. Try again from Creator Studio when you are ready.")

    flow = build_flow(CHANNEL_SCOPES, state=state, code_verifier=request.session.get("channel_code_verifier"))
    try:
        flow.fetch_token(code=code)
    except Exception:
        logger.warning("oauth_token_exchange_failed", exc_info=True)
        return _oauth_done_html("Channel not connected", "Google did not accept the sign-in. Check the Client ID and Secret in Settings, then connect again.")
    creds = flow.credentials
    request.session.pop("channel_oauth_state", None)
    request.session.pop("channel_code_verifier", None)

    new_access_enc = encrypt(creds.token)
    new_refresh_enc = encrypt(creds.refresh_token or "")
    new_expiry = creds.expiry.replace(tzinfo=dt.timezone.utc) if creds.expiry else None

    # Fetch channel identity right away so reconnect updates the existing row instead of duplicating it.
    info: dict = {}
    sections: list[dict] | None = None
    try:
        from googleapiclient.discovery import build

        yt_client = build("youtube", "v3", credentials=creds, cache_discovery=False)
        resp = yt_client.channels().list(part="snippet,brandingSettings,statistics,contentDetails", mine=True).execute()
        items = resp.get("items", [])
        if items:
            info = items[0]
            try:
                sec_resp = yt_client.channelSections().list(part="snippet,contentDetails", mine=True).execute()
                sections = list(sec_resp.get("items", []))
            except Exception:
                logger.warning("oauth_callback_sections_fetch_failed", exc_info=True)
                sections = None
    except Exception:
        logger.warning("oauth_callback_channel_fetch_failed", exc_info=True)
        info = {}

    real_channel_id = str(info.get("id") or "")
    existing = (
        db.execute(select(YouTubeChannel).where(YouTubeChannel.channel_id == real_channel_id)).scalars().first()
        if real_channel_id
        else None
    )

    # Remove any old stuck pending placeholders for this user now that we have a real OAuth callback.
    if real_channel_id:
        stale_pending = (
            db.execute(
                select(YouTubeChannel).where(
                    YouTubeChannel.owner_id == user.id,
                    YouTubeChannel.channel_id.like("pending-%"),
                )
            )
            .scalars()
            .all()
        )
        for stale in stale_pending:
            db.delete(stale)

    reconnected = False
    if existing is not None:
        existing.owner_id = user.id
        existing.access_token_enc = new_access_enc
        if new_refresh_enc:
            existing.refresh_token_enc = new_refresh_enc
        existing.token_expiry = new_expiry
        existing.signin_expired = False
        apply_channel_profile_info(existing, info, sections=sections)
        channel = existing
        reconnected = True
    else:
        channel_id_value = real_channel_id or f"pending-{user.id}-{int(dt.datetime.now().timestamp())}"
        channel = YouTubeChannel(
            owner_id=user.id,
            channel_id=channel_id_value,
            channel_title="(syncing...)",
            access_token_enc=new_access_enc,
            refresh_token_enc=new_refresh_enc,
            token_expiry=new_expiry,
        )
        if info:
            apply_channel_profile_info(channel, info, sections=sections)
        db.add(channel)

    db.commit()
    db.refresh(channel)
    enqueue(task_sync_youtube_channel, channel.id)
    title = "YouTube channel reconnected" if reconnected else "YouTube channel connected"
    message = (
        f"Updated permissions and tokens for {channel.channel_title}. Return to Creator Studio and try again."
        if reconnected
        else "Sync started. Return to Creator Studio to view your videos."
    )
    return _oauth_done_html(title, message)


@router.post("/api/channel/sync-all")
def sync_all_channels(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Queue a background sync for every connected channel not already syncing."""
    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    queued = 0
    for channel in channels:
        if is_channel_sync_active(channel.id):
            continue
        enqueue(task_sync_youtube_channel, channel.id)
        queued += 1
    return {"ok": True, "queued": queued, "total": len(channels)}


@router.post("/api/channel/{channel_db_id}/sync")
def sync_channel(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Queue a background sync for one connected channel."""
    channel = db.get(YouTubeChannel, channel_db_id)
    if channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404)
    if is_channel_sync_active(channel.id):
        return {"ok": True, "already_running": True}
    enqueue(task_sync_youtube_channel, channel.id)
    return {"ok": True, "already_running": False}


_TRAFFIC_NAMES = {
    "YT_SEARCH": "YouTube search", "SHORTS": "Shorts feed", "SUBSCRIBER": "Home and subscriptions", "RELATED_VIDEO": "Suggested videos",
    "EXT_URL": "Other websites and apps", "YT_CHANNEL": "Channel pages", "NOTIFICATION": "Notifications", "PLAYLIST": "Playlists",
    "NO_LINK_OTHER": "Direct or unknown", "NO_LINK_EMBEDDED": "Embedded players", "YT_OTHER_PAGE": "Other YouTube pages",
    "END_SCREEN": "End screens", "HASHTAGS": "Hashtags", "ADVERTISING": "Ads",
}
_ANALYTICS_TTL_S = 1800
_analytics_cache: dict[tuple[int, int], tuple[float, dict]] = {}


@router.get("/api/channel/{channel_db_id}/analytics")
def channel_analytics(channel_db_id: int, days: int = Query(28, ge=7, le=365), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Watch time, subscriber growth, traffic sources and top videos of the last `days` days, from YouTube Analytics."""
    channel = db.get(YouTubeChannel, channel_db_id)
    if channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404)
    hit = _analytics_cache.get((channel_db_id, days))
    if hit and time.monotonic() - hit[0] < _ANALYTICS_TTL_S:
        return hit[1]
    end = dt.date.today() - dt.timedelta(days=1)  # today is never complete
    try:
        data = YouTubeService(channel, db).fetch_analytics(end - dt.timedelta(days=days - 1), end)
    except Exception as exc:
        logger.warning("youtube_analytics_failed", exc_info=True)
        text = str(exc)
        if "accessNotConfigured" in text or "has not been used" in text or "is disabled" in text:
            detail = "Turn on the YouTube Analytics API in your Google Cloud project, wait a few minutes, then try again."
        elif "insufficient" in text.lower():
            detail = "Connect this channel again in Settings to allow analytics."
        else:
            detail = "YouTube Analytics did not answer. Try again later."
        raise HTTPException(status_code=502, detail=detail) from exc
    daily, titles = data["daily"], {v.video_id: v.title for v in channel.videos}
    views = sum(d["views"] for d in daily)
    watched = sum(d["estimatedMinutesWatched"] for d in daily)
    result = {
        "days": days,
        "totals": {
            "views": views, "watch_minutes": watched, "average_view_seconds": round(watched * 60 / views) if views else 0,
            "subscribers_gained": sum(d["subscribersGained"] for d in daily), "subscribers_lost": sum(d["subscribersLost"] for d in daily),
        },
        "daily": [{"date": d["day"], "views": d["views"], "watch_minutes": d["estimatedMinutesWatched"],
                   "subscribers": d["subscribersGained"] - d["subscribersLost"]} for d in daily],
        "traffic": [{"source": _TRAFFIC_NAMES.get(t["insightTrafficSourceType"], t["insightTrafficSourceType"].replace("_", " ").capitalize()),
                     "views": t["views"], "watch_minutes": t["estimatedMinutesWatched"]} for t in data["traffic"] if t["views"]],
        "top": [{"video_id": t["video"], "title": titles.get(t["video"], t["video"]), "views": t["views"], "watch_minutes": t["estimatedMinutesWatched"],
                 "average_view_seconds": t["averageViewDuration"], "subscribers": t["subscribersGained"]} for t in data["top"]],
    }
    _analytics_cache[(channel_db_id, days)] = (time.monotonic(), result)
    return result


@router.delete("/api/channel/{channel_db_id}")
def disconnect_channel(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channel = db.get(YouTubeChannel, channel_db_id)
    if channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404)
    db.delete(channel)
    db.commit()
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
def video_comments(
    video_db_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return paginated local-DB comments for one synced video."""
    video = _owned_video(db, user, video_db_id)
    comments = sorted(video.comments, key=lambda c: c.like_count, reverse=True)
    comments_page = paginate_items([comment_to_dict(c) for c in comments], page=page, page_size=page_size)
    return {"video": video_to_dict(video), "comments": comments_page["items"], "comments_page": comments_page}
