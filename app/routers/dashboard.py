from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.advisor_agent import brief_to_dict, generate_and_save_advisor_brief, get_latest_advisor_brief
from app.auth.deps import get_current_user
from app.config import get_settings
from app.content_tags import VIDEO_TAGS
from app.database import get_db
from app.date_filters import as_utc, get_range_cutoff, is_in_range, normalize_range, range_label, range_options_payload
from app.models import BackgroundJob, ContentAsset, User, YouTubeChannel
from app.pagination import paginate_items
from app.routers.channel import _compute_trend, _tag_breakdown
from app.serializers import asset_to_dict, channel_profile_to_dict, job_to_dict, video_to_dict
from app.styles import SCRIPT_VIDEO_STYLES
from app.tasks import is_channel_sync_active, task_refresh_channel_profile
from app.worker import enqueue

router = APIRouter(prefix="/api", tags=["dashboard"])

_PROFILE_REFRESH_ATTEMPTED: set[int] = set()


def _maybe_enqueue_profile_refresh(channels: list[YouTubeChannel], google_configured: bool) -> None:
    """Backfill avatar/title once per process for channels linked before thumbnails were stored."""
    if not google_configured:
        return
    for channel in channels:
        is_synced = bool(channel.channel_id) and not channel.channel_id.startswith("pending-")
        has_token = bool(channel.access_token_enc or channel.refresh_token_enc)
        if not is_synced or channel.thumbnail_url or not has_token:
            continue
        if channel.id in _PROFILE_REFRESH_ATTEMPTED:
            continue
        _PROFILE_REFRESH_ATTEMPTED.add(channel.id)
        enqueue(task_refresh_channel_profile, channel.id)


@router.get("/bootstrap")
def bootstrap(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return startup metadata, app settings summary, and linked YouTube channel profiles."""
    s = get_settings()
    google_configured = bool(s.google_client_id and s.google_client_secret)
    channels = (
        db.execute(
            select(YouTubeChannel)
            .where(YouTubeChannel.owner_id == user.id)
            .order_by(YouTubeChannel.connected_at.asc(), YouTubeChannel.id.asc())
        )
        .scalars()
        .all()
    )
    _maybe_enqueue_profile_refresh(channels, google_configured)
    channel_profiles = []
    for c in channels:
        profile = channel_profile_to_dict(c)
        profile["is_syncing"] = profile["is_syncing"] or is_channel_sync_active(c.id)
        channel_profiles.append(profile)
    return {
        "user": {"id": user.id, "name": user.name},
        "channels": channel_profiles,
        "google_configured": google_configured,
        "sync_interval_minutes": s.sync_interval_minutes,
        "setup_needed": not s.setup_dismissed,
        "setup_dismissed": s.setup_dismissed,
        "llm_model": s.llm_model,
        "base_url": s.base_url,
        "styles": SCRIPT_VIDEO_STYLES,
        "tags": VIDEO_TAGS,
    }


def _build_asset_counts(assets: list[ContentAsset]) -> dict[str, int]:
    return {
        "total": len(assets),
        "short": sum(1 for a in assets if a.kind == "short"),
        "long": sum(1 for a in assets if a.kind == "long"),
        "pdf": sum(1 for a in assets if a.kind == "pdf"),
        "done": sum(1 for a in assets if a.status == "done"),
        "active": sum(1 for a in assets if a.status in ("queued", "processing")),
        "draft": sum(1 for a in assets if a.status == "draft"),
        "attention": sum(1 for a in assets if a.status in ("failed", "needs_implementation")),
    }


def _latest_sync_timestamp(channels: list[YouTubeChannel]) -> str | None:
    timestamps = [as_utc(c.last_synced_at) for c in channels if c.last_synced_at is not None]
    if not timestamps:
        return None
    return max(timestamps).isoformat()


@router.get("/dashboard")
def dashboard_data(
    kind: str = Query("all"),
    range_key: str = Query("all", alias="range"),
    q: str = Query(""),
    assets_page: int = Query(1, ge=1),
    assets_page_size: int = Query(8, ge=1, le=50),
    tags_page: int = Query(1, ge=1),
    tags_page_size: int = Query(5, ge=1, le=50),
    jobs_limit: int = Query(5, ge=1, le=20),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return range-filtered, paginated local-DB analytics for the Dashboard."""
    s = get_settings()
    active_range = normalize_range(range_key)
    cutoff = get_range_cutoff(active_range)
    query_text = q.strip().lower()

    raw_assets = (
        db.execute(
            select(ContentAsset).where(ContentAsset.owner_id == user.id).order_by(ContentAsset.updated_at.desc())
        )
        .scalars()
        .all()
    )
    all_assets = [a for a in raw_assets if is_in_range(a.updated_at, cutoff)]
    assets = all_assets if kind == "all" else [a for a in all_assets if a.kind == kind]
    if query_text:
        assets = [
            a
            for a in assets
            if query_text in f"{a.title} {a.kind} {a.source_type} {a.status}".lower()
        ]
    asset_counts = _build_asset_counts(all_assets)
    assets_paged = paginate_items(
        [asset_to_dict(a) for a in assets],
        page=assets_page,
        page_size=assets_page_size,
    )

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    all_videos = [v for c in channels for v in c.videos if is_in_range(v.published_at, cutoff)]
    total_views = sum(v.view_count for v in all_videos)
    total_likes = sum(v.like_count for v in all_videos)
    total_comments = sum(v.comment_count for v in all_videos)
    video_count = len(all_videos)
    avg_views = total_views // video_count if video_count else 0
    engagement_rate = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views else 0.0

    tag_breakdown = _tag_breakdown(all_videos)
    tag_breakdown_page = paginate_items(tag_breakdown, page=tags_page, page_size=tags_page_size)
    max_tag_views = max((r["avg_views"] for r in tag_breakdown), default=0)
    top_videos = sorted(all_videos, key=lambda v: v.view_count, reverse=True)[:5]
    trend = _compute_trend(all_videos, cutoff=cutoff, db=db)

    channel_summary = {
        "connected": len(channels) > 0,
        "channel_count": len(channels),
        "primary_title": channels[0].channel_title if channels else "",
        "video_count": video_count,
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "avg_views": avg_views,
        "engagement_rate": engagement_rate,
        "top_tag": tag_breakdown[0] if tag_breakdown else None,
        "tag_breakdown": tag_breakdown_page["items"],
        "tag_breakdown_page": tag_breakdown_page,
        "max_tag_views": max_tag_views,
        "top_videos": [video_to_dict(v) for v in top_videos],
        "trend": trend,
        "last_synced_at": _latest_sync_timestamp(channels),
        "sync_interval_minutes": s.sync_interval_minutes,
        "is_syncing": any(is_channel_sync_active(c.id) for c in channels),
    }

    recent_jobs = (
        db.execute(select(BackgroundJob).order_by(BackgroundJob.started_at.desc()).limit(jobs_limit))
        .scalars()
        .all()
    )
    running_jobs_count = db.execute(
        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status == "running")
    ).scalar_one()

    advisor_brief = get_latest_advisor_brief(db, user.id)
    if advisor_brief is None:
        advisor_brief = generate_and_save_advisor_brief(db, user.id)

    return {
        "kind_filter": kind,
        "range": active_range,
        "range_label": range_label(active_range),
        "range_options": range_options_payload(),
        "assets": assets_paged["items"],
        "assets_page": assets_paged,
        "asset_counts": asset_counts,
        "channel_summary": channel_summary,
        "recent_jobs": [job_to_dict(j) for j in recent_jobs],
        "running_jobs_count": running_jobs_count,
        "advisor_brief": brief_to_dict(advisor_brief),
        "advisor_interval_minutes": s.advisor_interval_minutes,
    }


@router.post("/dashboard/advisor/run")
def run_advisor_now(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Run the Studio Advisor Agent immediately and return the fresh paragraph brief."""
    brief = generate_and_save_advisor_brief(db, user.id)
    return {"ok": True, "advisor_brief": brief_to_dict(brief)}
