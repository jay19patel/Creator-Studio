from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.config import get_settings
from app.content_tags import VIDEO_TAGS
from app.database import get_db
from app.models import BackgroundJob, ContentAsset, NewsIdea, User, YouTubeChannel
from app.routers.channel import _tag_breakdown
from app.serializers import asset_to_dict, idea_to_dict, job_to_dict, video_to_dict
from app.styles import SCRIPT_VIDEO_STYLES

router = APIRouter(prefix="/api", tags=["dashboard"])


@router.get("/bootstrap")
def bootstrap(user: User = Depends(get_current_user)):
    s = get_settings()
    return {
        "user": {"id": user.id, "name": user.name},
        "google_configured": bool(s.google_client_id and s.google_client_secret),
        "setup_needed": not s.setup_dismissed,
        "setup_dismissed": s.setup_dismissed,
        "llm_model": s.llm_model,
        "base_url": s.base_url,
        "styles": SCRIPT_VIDEO_STYLES,
        "tags": VIDEO_TAGS,
    }


@router.get("/dashboard")
def dashboard_data(
    kind: str = Query("all"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    all_assets = (
        db.execute(
            select(ContentAsset).where(ContentAsset.owner_id == user.id).order_by(ContentAsset.updated_at.desc())
        )
        .scalars()
        .all()
    )
    assets = all_assets if kind == "all" else [a for a in all_assets if a.kind == kind]

    asset_counts = {
        "total": len(all_assets),
        "short": sum(1 for a in all_assets if a.kind == "short"),
        "long": sum(1 for a in all_assets if a.kind == "long"),
        "pdf": sum(1 for a in all_assets if a.kind == "pdf"),
        "done": sum(1 for a in all_assets if a.status == "done"),
        "active": sum(1 for a in all_assets if a.status in ("queued", "processing")),
        "draft": sum(1 for a in all_assets if a.status == "draft"),
        "attention": sum(1 for a in all_assets if a.status in ("failed", "needs_implementation")),
    }

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    all_videos = [v for c in channels for v in c.videos]
    total_views = sum(v.view_count for v in all_videos)
    total_likes = sum(v.like_count for v in all_videos)
    total_comments = sum(v.comment_count for v in all_videos)
    engagement_rate = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views else 0.0

    tag_breakdown = _tag_breakdown(all_videos)
    max_tag_views = max((r["avg_views"] for r in tag_breakdown), default=0)
    top_videos = sorted(all_videos, key=lambda v: v.view_count, reverse=True)[:4]
    daily: dict[str, int] = {}
    for v in all_videos:
        for snap in v.snapshots:
            day = snap.snapshot_date.isoformat()
            daily[day] = daily.get(day, 0) + snap.view_count
    trend = [{"date": d, "views": daily[d]} for d in sorted(daily)[-14:]]

    channel_summary = {
        "connected": len(channels) > 0,
        "channel_count": len(channels),
        "primary_title": channels[0].channel_title if channels else "",
        "video_count": len(all_videos),
        "total_views": total_views,
        "total_likes": total_likes,
        "total_comments": total_comments,
        "engagement_rate": engagement_rate,
        "top_tag": tag_breakdown[0] if tag_breakdown else None,
        "tag_breakdown": tag_breakdown[:5],
        "max_tag_views": max_tag_views,
        "top_videos": [video_to_dict(v) for v in top_videos],
        "trend": trend,
    }

    unused_ideas_count = db.execute(
        select(func.count()).select_from(NewsIdea).where(NewsIdea.owner_id == user.id, NewsIdea.status == "new")
    ).scalar_one()
    recent_ideas = (
        db.execute(
            select(NewsIdea)
            .where(NewsIdea.owner_id == user.id, NewsIdea.status == "new")
            .order_by(NewsIdea.created_at.desc())
            .limit(3)
        )
        .scalars()
        .all()
    )

    recent_jobs = db.execute(select(BackgroundJob).order_by(BackgroundJob.started_at.desc()).limit(5)).scalars().all()
    running_jobs_count = db.execute(
        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status == "running")
    ).scalar_one()

    return {
        "kind_filter": kind,
        "assets": [asset_to_dict(a) for a in assets],
        "asset_counts": asset_counts,
        "channel_summary": channel_summary,
        "unused_ideas_count": unused_ideas_count,
        "recent_ideas": [idea_to_dict(i) for i in recent_ideas],
        "recent_jobs": [job_to_dict(j) for j in recent_jobs],
        "running_jobs_count": running_jobs_count,
    }
