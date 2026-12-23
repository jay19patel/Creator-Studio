"""Interactive Content Calendar & Upload Scheduler API."""

from __future__ import annotations

import calendar as pycal
import datetime as dt
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.date_filters import as_utc, local_date
from app.models import ContentAsset, User, YouTubeChannel
from app.serializers import asset_to_dict, video_to_dict
from app.routers.script_video import YouTubeUploadPayload, upload_script_to_youtube
from app.tasks import task_check_copyright
from app.youtube.service import YouTubeService

router = APIRouter(prefix="/api/calendar", tags=["calendar"])

_ALLOWED_MODES = frozenset({"local", "youtube"})
_ALLOWED_UPLOAD_STATUSES = frozenset({"not_scheduled", "scheduled", "uploaded", "failed"})


class SchedulePayload(BaseModel):
    scheduled_for: str  # ISO 8601 datetime (or YYYY-MM-DDTHH:MM)
    schedule_mode: str = "local"  # local | youtube
    require_greenflag: bool = True
    allow_reschedule: bool = False


class UploadStatusPayload(BaseModel):
    upload_status: str  # not_scheduled | scheduled | uploaded | failed
    youtube_video_id: str = ""


def _parse_month(month: str | None) -> tuple[int, int]:
    now = dt.datetime.now()
    if not month:
        return now.year, now.month
    try:
        parts = month.strip().split("-")
        year, mon = int(parts[0]), int(parts[1])
        if 1 <= mon <= 12 and 2000 <= year <= 2100:
            return year, mon
    except (ValueError, IndexError):
        pass
    raise HTTPException(status_code=400, detail="Month must be in YYYY-MM format.")


def _parse_date(date_str: str) -> dt.date:
    try:
        return dt.date.fromisoformat(date_str.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date must be in YYYY-MM-DD format.") from exc


def _parse_schedule_datetime(raw: str) -> dt.datetime:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Schedule date & time are required.")
    try:
        parsed = dt.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid date/time format.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _owned_asset(db: Session, user: User, asset_id: int) -> ContentAsset:
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Content item not found.")
    return asset


def _cancel_youtube_schedule(db: Session, user: User, asset: ContentAsset) -> None:
    """If YouTube is holding this video for a publish time, cancel that first, or it would still go public."""
    if not (asset.upload_status == "scheduled" and asset.schedule_mode == "youtube" and asset.youtube_video_id):
        return
    if asset.scheduled_for is not None and as_utc(asset.scheduled_for) <= dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=400, detail="YouTube has already published this video. Use Mark uploaded instead.")
    channel = db.execute(
        select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id).order_by(YouTubeChannel.id.asc())
    ).scalars().first()
    if channel is None:
        raise HTTPException(status_code=400, detail="Reconnect your YouTube channel to cancel this publish time.")
    try:
        YouTubeService(channel, db).schedule_existing_video(asset.youtube_video_id, None)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not cancel the publish time on YouTube: {exc}") from exc


@router.get("")
def calendar_month(
    month: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return monthly calendar data: published YouTube videos, snapshot stats, and scheduled items."""
    year, mon = _parse_month(month or None)
    last_day = pycal.monthrange(year, mon)[1]
    start_date = dt.date(year, mon, 1)
    end_date = dt.date(year, mon, last_day)

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    all_videos = [v for c in channels for v in c.videos]

    days_map: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "published_videos": [],
            "scheduled_items": [],
            "snapshot_views": 0,
            "published_views": 0,
            "published_likes": 0,
            "published_comments": 0,
        }
    )

    for v in all_videos:
        pub = as_utc(v.published_at)
        if pub is not None and start_date <= local_date(pub) <= end_date:
            key = local_date(pub).isoformat()
            bucket = days_map[key]
            bucket["published_videos"].append(video_to_dict(v))
            bucket["published_views"] += v.view_count
            bucket["published_likes"] += v.like_count
            bucket["published_comments"] += v.comment_count
        for snap in v.snapshots:
            if start_date <= snap.snapshot_date <= end_date:
                days_map[snap.snapshot_date.isoformat()]["snapshot_views"] += snap.view_count

    assets = (
        db.execute(select(ContentAsset).where(ContentAsset.owner_id == user.id).order_by(ContentAsset.updated_at.desc()))
        .scalars()
        .all()
    )
    unscheduled_items: list[dict[str, Any]] = []
    ready_to_schedule: list[dict[str, Any]] = []
    serialized_assets = [asset_to_dict(a) for a in assets]
    for a, item in zip(assets, serialized_assets, strict=True):
        sched = as_utc(a.scheduled_for)
        if sched is not None and start_date <= local_date(sched) <= end_date:
            days_map[local_date(sched).isoformat()]["scheduled_items"].append(item)
        if a.upload_status not in ("uploaded", "scheduled") and sched is None:
            unscheduled_items.append(item)
            if item["pipeline_stage"] == "ready_to_upload":
                ready_to_schedule.append(item)

    counts = {
        "processing": sum(1 for item in serialized_assets if item["pipeline_stage"] == "processing"),
        "copyright_check": sum(1 for item in serialized_assets if item["pipeline_stage"] == "copyright_check"),
        "ready_to_upload": len(ready_to_schedule),
        "scheduled": sum(1 for a in assets if a.upload_status == "scheduled"),
        "uploaded": sum(1 for a in assets if a.upload_status == "uploaded"),
        "greenflag": sum(1 for a in assets if a.copyright_check and a.copyright_check.status == "clear"),
        "flagged": sum(1 for a in assets if a.copyright_check and a.copyright_check.status == "flagged"),
        "published_this_month": sum(len(d["published_videos"]) for d in days_map.values()),
    }

    return {
        "month": f"{year:04d}-{mon:02d}",
        "year": year,
        "month_num": mon,
        "days_in_month": last_day,
        "first_weekday": start_date.weekday(),  # Monday = 0 .. Sunday = 6
        "days": dict(days_map),
        "unscheduled": unscheduled_items,
        "ready_to_schedule": ready_to_schedule,
        "counts": counts,
    }


@router.get("/day")
def calendar_day_detail(
    date: str = Query(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return detailed stats, published YouTube videos, and scheduled assets for a specific day."""
    target = _parse_date(date)
    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    all_videos = [v for c in channels for v in c.videos]

    published_videos = []
    snapshot_views = 0
    snapshot_likes = 0
    snapshot_comments = 0
    for v in all_videos:
        pub = as_utc(v.published_at)
        if pub is not None and local_date(pub) == target:
            published_videos.append(video_to_dict(v))
        for snap in v.snapshots:
            if snap.snapshot_date == target:
                snapshot_views += snap.view_count
                snapshot_likes += snap.like_count
                snapshot_comments += snap.comment_count

    published_videos.sort(key=lambda x: x["view_count"], reverse=True)

    assets = (
        db.execute(select(ContentAsset).where(ContentAsset.owner_id == user.id).order_by(ContentAsset.scheduled_for.asc()))
        .scalars()
        .all()
    )
    scheduled_items = [
        asset_to_dict(a)
        for a in assets
        if a.scheduled_for is not None and local_date(a.scheduled_for) == target
    ]

    return {
        "date": target.isoformat(),
        "stats": {
            "published_count": len(published_videos),
            "published_views": sum(v["view_count"] for v in published_videos),
            "published_likes": sum(v["like_count"] for v in published_videos),
            "published_comments": sum(v["comment_count"] for v in published_videos),
            "snapshot_views": snapshot_views,
            "snapshot_likes": snapshot_likes,
            "snapshot_comments": snapshot_comments,
            "scheduled_count": len(scheduled_items),
            "uploaded_count": sum(1 for a in scheduled_items if a["upload_status"] == "uploaded"),
        },
        "published_videos": published_videos,
        "scheduled_items": scheduled_items,
    }


@router.post("/check/{asset_id}")
def run_pre_upload_check_now(
    asset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run the advisory pre-upload / copyright greenflag check immediately and return the updated item."""
    _owned_asset(db, user, asset_id)
    task_check_copyright(asset_id)
    db.expire_all()
    asset = _owned_asset(db, user, asset_id)
    return {"ok": True, "asset": asset_to_dict(asset)}


@router.post("/schedule/{asset_id}")
def schedule_asset(
    asset_id: int,
    payload: SchedulePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Schedule a greenflagged content item on the calendar (locks item until removed)."""
    asset = _owned_asset(db, user, asset_id)
    if asset.upload_status == "uploaded":
        raise HTTPException(status_code=400, detail="This video is already uploaded to YouTube.")
    if not payload.allow_reschedule and asset.upload_status == "scheduled" and asset.scheduled_for is not None:
        raise HTTPException(
            status_code=400,
            detail="This video is already scheduled on the calendar. Remove it first before scheduling it again.",
        )

    mode = (payload.schedule_mode or "local").strip().lower()
    if mode not in _ALLOWED_MODES:
        raise HTTPException(status_code=400, detail="Schedule mode must be 'local' or 'youtube'.")

    target_dt = _parse_schedule_datetime(payload.scheduled_for)
    if local_date(target_dt) < dt.date.today():
        raise HTTPException(status_code=400, detail="Pick today or a future date to schedule content.")

    if payload.require_greenflag:
        from pathlib import Path

        if not asset.output_path or not Path(asset.output_path).exists() or Path(asset.output_path).stat().st_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Cannot schedule without a video file. Record in Facecam or render the video first.",
            )
        check = asset.copyright_check
        if check is None or check.status != "clear":
            raise HTTPException(
                status_code=400,
                detail="Run the copyright check first and get a Greenflag (clear) before scheduling.",
            )

    if mode == "youtube":
        # Really hand it to YouTube (publishAt); a calendar label alone would never publish anything.
        upload_script_to_youtube(asset_id, YouTubeUploadPayload(scheduled_for=payload.scheduled_for), user, db)
        db.refresh(asset)
        return {"ok": True, "asset": asset_to_dict(asset)}

    _cancel_youtube_schedule(db, user, asset)
    asset.scheduled_for = target_dt
    asset.schedule_mode = mode
    asset.upload_status = "scheduled"
    db.commit()
    db.refresh(asset)
    return {"ok": True, "asset": asset_to_dict(asset)}


@router.delete("/schedule/{asset_id}")
def unschedule_asset(
    asset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Remove an un-published item from the calendar so it can be selected again."""
    asset = _owned_asset(db, user, asset_id)
    if asset.upload_status == "uploaded":
        raise HTTPException(status_code=400, detail="Cannot unschedule a video that is already uploaded to YouTube.")
    _cancel_youtube_schedule(db, user, asset)
    asset.scheduled_for = None
    if asset.upload_status == "scheduled":
        asset.upload_status = "not_scheduled"
    db.commit()
    db.refresh(asset)
    return {"ok": True, "asset": asset_to_dict(asset)}


@router.post("/upload-status/{asset_id}")
def set_upload_status(
    asset_id: int,
    payload: UploadStatusPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update whether a scheduled item has been uploaded to YouTube."""
    asset = _owned_asset(db, user, asset_id)
    status_val = (payload.upload_status or "").strip().lower()
    if status_val not in _ALLOWED_UPLOAD_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid upload status.")
    asset.upload_status = status_val
    if payload.youtube_video_id:
        asset.youtube_video_id = payload.youtube_video_id.strip()[:64]
    if status_val == "uploaded" and asset.uploaded_at is None:
        asset.uploaded_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    db.refresh(asset)
    return {"ok": True, "asset": asset_to_dict(asset)}
