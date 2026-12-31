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
from app.agents.growth import get_strategy, is_idea_refresh_active, task_refresh_ideas
from app.agents.pipeline import advance_run, is_due
from app.agents.planner import continue_plans, start_due_items, task_write_plan
from app.config import get_settings
from app.database import SessionLocal
from app.date_filters import as_utc
from app.models import ContentPlan, PipelineRun, PipelineStage, User, YouTubeChannel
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
_BANNER_RETRY = dt.timedelta(hours=6)
_last_attempt: dict[tuple[str, int], dt.datetime] = {}


def _attempted_within(kind: str, entity_id: int, wait: dt.timedelta, now: dt.datetime) -> bool:
    """True if this was already tried less than `wait` ago, else record the attempt. A failed run leaves its
    "last done" date unchanged, so without this it would be retried on every 30-second tick."""
    last = _last_attempt.get((kind, entity_id))
    if last is not None and now - last < wait:
        return True
    _last_attempt[(kind, entity_id)] = now
    return False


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
            if _attempted_within("sync", channel.id, dt.timedelta(minutes=interval), ref):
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
            if _attempted_within("banner", channel.id, _BANNER_RETRY, ref):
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
            if _attempted_within("advisor", user.id, dt.timedelta(minutes=interval), ref):
                continue
            enqueue(task_advisor_review, user.id)
            queued_ids.append(user.id)
            logger.info("advisor_review_enqueued", extra={"owner_id": user.id, "interval_minutes": interval})
    except Exception:
        logger.warning("advisor_schedule_check_failed", exc_info=True)
    finally:
        db.close()

    return queued_ids


def run_due_pipeline_stages(now: dt.datetime | None = None) -> list[int]:
    """Enqueue every PipelineRun whose current stage is ready (or whose wait timer has elapsed)."""
    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    queued_ids: list[int] = []
    db = SessionLocal()
    try:
        runs = db.execute(select(PipelineRun).where(PipelineRun.status.in_(("ready", "waiting")))).scalars().all()
        for run in runs:
            if not is_due(run, ref):
                continue
            enqueue(advance_run, run.id, heavy=run.stage == PipelineStage.production)
            queued_ids.append(run.id)
            logger.info("pipeline_stage_enqueued", extra={"run_id": run.id, "stage": run.stage.value})
    except Exception:
        logger.warning("pipeline_schedule_check_failed", exc_info=True)
    finally:
        db.close()
    return queued_ids


def run_due_plans(now: dt.datetime | None = None) -> list[int]:
    """Start planned videos whose making time has come, and continue plans whose writing a restart cut off."""
    db = SessionLocal()
    try:
        continue_plans(db, as_utc(now) or dt.datetime.now(dt.timezone.utc))
        for plan_id in db.execute(select(ContentPlan.id).where(ContentPlan.status == "planning")).scalars():
            enqueue(task_write_plan, plan_id)  # does nothing while it is already being written
        return start_due_items(db, as_utc(now) or dt.datetime.now(dt.timezone.utc))
    except Exception:
        logger.warning("plan_schedule_check_failed", exc_info=True)
        return []
    finally:
        db.close()


def run_due_idea_generation(now: dt.datetime | None = None) -> list[int]:
    """Re-rank Growth-agent ideas for onboarded channels when idea_refresh_minutes has elapsed."""
    interval = int(getattr(get_settings(), "idea_refresh_minutes", 0) or 0)
    if interval <= 0:
        return []
    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    queued_ids: list[int] = []
    db = SessionLocal()
    try:
        for channel in db.execute(select(YouTubeChannel)).scalars().all():
            strategy = get_strategy(db, channel.id)
            if strategy is None or not (channel.access_token_enc or channel.refresh_token_enc) or is_idea_refresh_active(channel.id):
                continue
            last = as_utc(strategy.ideas_refreshed_at)
            if last is not None and (ref - last) < dt.timedelta(minutes=interval):
                continue
            enqueue(task_refresh_ideas, channel.id)
            queued_ids.append(channel.id)
            logger.info("idea_refresh_enqueued", extra={"channel_db_id": channel.id, "interval_minutes": interval})
    except Exception:
        logger.warning("idea_schedule_check_failed", exc_info=True)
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
        run_due_plans()
        run_due_pipeline_stages()
        run_due_idea_generation()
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
