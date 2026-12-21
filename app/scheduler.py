"""Lightweight background auto-sync scheduler for linked YouTube channels.

Reads only from the local SQLite database to check staleness, and only enqueues
a YouTube API sync when the configured interval has elapsed.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import select

from app.advisor_agent import get_latest_advisor_brief
from app.config import get_settings
from app.database import SessionLocal
from app.date_filters import as_utc
from app.models import User, YouTubeChannel
from app.tasks import (
    is_banner_refresh_active,
    is_channel_sync_active,
    task_advisor_review,
    task_refresh_channel_banner,
    task_sync_youtube_channel,
)
from app.worker import enqueue

logger = logging.getLogger(__name__)

_CHECK_INTERVAL_SECONDS = 30
_stop_event = threading.Event()
_scheduler_thread: threading.Thread | None = None


def run_due_channel_syncs(now: dt.datetime | None = None) -> list[int]:
    """Enqueue syncs for channels whose local cache is older than sync_interval_minutes."""
    s = get_settings()
    interval = int(getattr(s, "sync_interval_minutes", 0) or 0)
    if interval <= 0:
        return []
    if not (s.google_client_id and s.google_client_secret):
        return []

    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    threshold = ref - dt.timedelta(minutes=interval)
    queued_ids: list[int] = []

    db = SessionLocal()
    try:
        channels = db.execute(select(YouTubeChannel)).scalars().all()
        for channel in channels:
            if not channel.channel_id or channel.channel_id.startswith("pending-"):
                continue
            has_token = bool(channel.access_token_enc or channel.refresh_token_enc)
            if not has_token or is_channel_sync_active(channel.id):
                continue
            last_sync = as_utc(channel.last_synced_at)
            if last_sync is not None and last_sync > threshold:
                continue
            enqueue(task_sync_youtube_channel, channel.id)
            queued_ids.append(channel.id)
            logger.info(
                "auto_sync_enqueued",
                extra={"channel_db_id": channel.id, "interval_minutes": interval},
            )
    except Exception:
        logger.warning("auto_sync_check_failed", exc_info=True)
    finally:
        db.close()

    return queued_ids


def run_due_banner_refreshes(now: dt.datetime | None = None) -> list[int]:
    """Enqueue banner refresh jobs for channels whose rotation interval has elapsed."""
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        return []

    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    queued_ids: list[int] = []

    db = SessionLocal()
    try:
        channels = db.execute(select(YouTubeChannel)).scalars().all()
        for channel in channels:
            days = int(getattr(channel, "banner_rotation_days", 0) or 0)
            if days <= 0:
                continue
            has_token = bool(channel.access_token_enc or channel.refresh_token_enc)
            if not has_token or is_banner_refresh_active(channel.id):
                continue
            last_banner = as_utc(channel.banner_last_updated_at)
            if last_banner is not None and (ref - last_banner) < dt.timedelta(days=days):
                continue
            enqueue(task_refresh_channel_banner, channel.id)
            queued_ids.append(channel.id)
            logger.info(
                "auto_banner_refresh_enqueued",
                extra={"channel_db_id": channel.id, "rotation_days": days},
            )
    except Exception:
        logger.warning("auto_banner_check_failed", exc_info=True)
    finally:
        db.close()

    return queued_ids


def run_due_advisor_briefs(now: dt.datetime | None = None) -> list[int]:
    """Enqueue the Studio Advisor Agent when advisor_interval_minutes has elapsed."""
    s = get_settings()
    interval = int(getattr(s, "advisor_interval_minutes", 0) or 0)
    if interval <= 0:
        return []

    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    queued_ids: list[int] = []
    db = SessionLocal()
    try:
        users = db.execute(select(User)).scalars().all()
        for user in users:
            latest = get_latest_advisor_brief(db, user.id)
            last_dt = as_utc(latest.generated_at) if latest is not None else None
            if last_dt is not None and (ref - last_dt) < dt.timedelta(minutes=interval):
                continue
            enqueue(task_advisor_review, user.id)
            queued_ids.append(user.id)
            logger.info("advisor_review_enqueued", extra={"owner_id": user.id, "interval_minutes": interval})
    except Exception:
        logger.warning("advisor_schedule_check_failed", exc_info=True)
    finally:
        db.close()

    return queued_ids


def _scheduler_loop() -> None:
    # Delay slightly on startup so app boot and health checks stay snappy.
    if _stop_event.wait(10):
        return
    while not _stop_event.is_set():
        run_due_channel_syncs()
        run_due_banner_refreshes()
        run_due_advisor_briefs()
        if _stop_event.wait(_CHECK_INTERVAL_SECONDS):
            return


def start_scheduler() -> None:
    """Start the background auto-sync scheduler thread once per process."""
    global _scheduler_thread
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return
    _stop_event.clear()
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop,
        name="studio-auto-sync",
        daemon=True,
    )
    _scheduler_thread.start()


def stop_scheduler() -> None:
    """Signal the background auto-sync scheduler thread to stop."""
    _stop_event.set()
