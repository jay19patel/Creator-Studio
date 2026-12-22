"""Scheduled Studio Advisor Agent: reviews system, channels, and content pipeline
from the local database and produces one concise, actionable paragraph for the Dashboard.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.channel_analysis import analyze_channel_profile
from app.config import get_settings
from app.llm import complete
from app.models import (
    AdvisorBrief,
    BackgroundJob,
    ContentAsset,
    ContentIdea,
    PipelineRun,
    YouTubeChannel,
)

logger = logging.getLogger(__name__)

ALLOWED_ADVISOR_INTERVALS: tuple[int, ...] = (0, 60, 360, 1440)


def _gather_studio_snapshot(db: Session, owner_id: int) -> dict[str, Any]:
    s = get_settings()
    channels = (
        db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == owner_id))
        .scalars()
        .all()
    )
    videos = [v for c in channels for v in c.videos]
    total_views = sum(v.view_count for v in videos)
    total_likes = sum(v.like_count for v in videos)
    total_comments = sum(v.comment_count for v in videos)
    engagement = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views else 0.0
    top_video = max(videos, key=lambda v: v.view_count, default=None)

    assets = (
        db.execute(select(ContentAsset).where(ContentAsset.owner_id == owner_id))
        .scalars()
        .all()
    )
    draft_scripts = sum(1 for a in assets if a.source_type == "facecam_recording" and a.status == "draft")
    ready_assets = sum(1 for a in assets if a.status == "done")
    attention_assets = sum(1 for a in assets if a.status in ("failed", "needs_implementation"))

    failed_jobs = db.execute(
        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status == "failed")
    ).scalar_one()

    primary_seo_score = analyze_channel_profile(channels[0])["score"] if channels else None
    primary_title = channels[0].channel_title if channels else ""
    primary_subs = int(channels[0].subscriber_count or 0) if channels else 0

    # Autonomous agents: newest run that is still going, the best open idea, and the latest Learn-stage lesson.
    run = db.execute(
        select(PipelineRun).where(PipelineRun.owner_id == owner_id, PipelineRun.status.notin_(("done", "failed")))
        .order_by(PipelineRun.updated_at.desc())
    ).scalars().first()
    run_asset = db.get(ContentAsset, run.asset_id) if run is not None and run.asset_id else None
    idea = db.execute(
        select(ContentIdea).where(ContentIdea.channel_id.in_([c.id for c in channels]), ContentIdea.status.in_(("suggested", "approved")))
        .order_by(ContentIdea.score.desc(), ContentIdea.id.desc())
    ).scalars().first() if channels else None
    lesson_run = db.execute(
        select(PipelineRun).where(PipelineRun.owner_id == owner_id, PipelineRun.lesson != "").order_by(PipelineRun.updated_at.desc())
    ).scalars().first()
    lesson_asset = db.get(ContentAsset, lesson_run.asset_id) if lesson_run is not None and lesson_run.asset_id else None

    return {
        "pipeline_run": f"\"{run_asset.title[:60] if run_asset else 'New video'}\" is at the {run.stage.value} stage ({run.status.replace('_', ' ')})" if run else "",
        "top_idea": f"{idea.title} ({idea.evidence_label})" if idea else "",
        "latest_lesson": f"\"{lesson_asset.title[:60] if lesson_asset else 'Last video'}\": {lesson_run.lesson}" if lesson_run else "",
        "channel_connected": len(channels) > 0,
        "primary_title": primary_title,
        "primary_subs": primary_subs,
        "primary_seo_score": primary_seo_score,
        "video_count": len(videos),
        "total_views": total_views,
        "engagement": engagement,
        "top_video_title": top_video.title if top_video else "",
        "top_video_views": top_video.view_count if top_video else 0,
        "draft_scripts": draft_scripts,
        "ready_assets": ready_assets,
        "attention_assets": attention_assets,
        "failed_jobs": int(failed_jobs),
        "has_ffmpeg": bool(s.effective_ffmpeg_path),
        "has_llm": bool(s.llm_model),
    }


def _build_smart_paragraph(snap: dict[str, Any]) -> str:
    sentences: list[str] = []
    if snap["channel_connected"]:
        title = snap["primary_title"] or "Your channel"
        seo_part = (
            f" with a {snap['primary_seo_score']}/100 profile SEO score"
            if snap["primary_seo_score"] is not None
            else ""
        )
        sentences.append(
            f"{title} currently tracks {snap['total_views']:,} views across {snap['video_count']} synced videos "
            f"({snap['engagement']}% engagement{seo_part})."
        )
        if snap["top_video_title"]:
            sentences.append(
                f"Your top performer is \"{snap['top_video_title'][:65]}\" ({snap['top_video_views']:,} views) — "
                "building a follow-up Short in the same angle is your highest-leverage move."
            )
    else:
        sentences.append("No YouTube channel is linked yet, so connect your account in Settings to unlock live analytics and tailored recommendations.")

    action_bits: list[str] = []
    if snap["draft_scripts"]:
        action_bits.append(f"{snap['draft_scripts']} draft script{'s' if snap['draft_scripts'] != 1 else ''} ready to record in Facecam")
    if action_bits:
        sentences.append(f"In your pipeline, you have {' and '.join(action_bits)}.")

    if snap["pipeline_run"]:
        sentences.append(f"Autonomous pipeline: {snap['pipeline_run']}.")
    if snap["top_idea"]:
        sentences.append(f"Top pending idea: {snap['top_idea']}.")
    if snap["latest_lesson"]:
        sentences.append(f"Latest lesson — {snap['latest_lesson']}")

    system_bits: list[str] = []
    if not snap["has_ffmpeg"]:
        system_bits.append("FFmpeg is missing")
    if snap["failed_jobs"]:
        system_bits.append(f"{snap['failed_jobs']} failed background job{'s' if snap['failed_jobs'] != 1 else ''}")
    if snap["attention_assets"]:
        system_bits.append(f"{snap['attention_assets']} content item{'s' if snap['attention_assets'] != 1 else ''} needing attention")

    if system_bits:
        sentences.append(f"System check flagged: {', '.join(system_bits)}.")
    else:
        sentences.append("System health looks clean with no blocking issues right now.")

    return " ".join(sentences)


def _build_ai_paragraph(snap: dict[str, Any]) -> str | None:
    if not get_settings().llm_model:
        return None
    prompt = (
        "You are a friendly, sharp YouTube Studio Advisor agent. Write ONE single clear paragraph "
        "(3-4 sentences max, plain text, no bullet points, no markdown headings) reviewing the creator's "
        "system health, channel performance, pipeline, and one clear next action to grow — reference the "
        "pipeline stage, the top pending idea and the latest lesson when they exist.\n\n"
        f"Data:\n"
        f"- Channel: {snap['primary_title'] or 'Not connected'} ({snap['primary_subs']} subs, SEO score: {snap['primary_seo_score']}/100)\n"
        f"- Synced videos: {snap['video_count']}, Total views: {snap['total_views']}, Engagement: {snap['engagement']}%\n"
        f"- Top video: {snap['top_video_title'] or 'none'} ({snap['top_video_views']} views)\n"
        f"- Ready assets: {snap['ready_assets']}, Draft Facecam scripts: {snap['draft_scripts']}, Items needing attention: {snap['attention_assets']}\n"
        f"- Failed jobs: {snap['failed_jobs']}\n"
        f"- Active pipeline run: {snap['pipeline_run'] or 'none'}\n"
        f"- Top pending video idea: {snap['top_idea'] or 'none'}\n"
        f"- Most recent lesson from a published video: {snap['latest_lesson'] or 'none yet'}\n"
        f"- FFmpeg installed: {snap['has_ffmpeg']}"
    )
    try:
        text = complete(prompt, max_tokens=220, timeout=35).replace("\n", " ").strip()
        text = " ".join(text.split())
        return text[:700] if len(text) >= 40 else None
    except Exception:
        logger.warning("advisor_agent_ai_fallback", exc_info=True)
        return None


def generate_and_save_advisor_brief(db: Session, owner_id: int) -> AdvisorBrief:
    """Run the Studio Advisor review and persist the latest one-paragraph brief."""
    snap = _gather_studio_snapshot(db, owner_id)
    ai_text = _build_ai_paragraph(snap)
    summary_text = ai_text if ai_text is not None else _build_smart_paragraph(snap)
    source = "ai" if ai_text is not None else "smart_summary"

    brief = AdvisorBrief(
        owner_id=owner_id,
        summary_text=summary_text,
        source=source,
        generated_at=dt.datetime.now(dt.timezone.utc),
    )
    db.add(brief)
    db.commit()
    db.refresh(brief)
    return brief


def get_latest_advisor_brief(db: Session, owner_id: int) -> AdvisorBrief | None:
    """Return the most recent saved advisor brief for an owner."""
    return (
        db.execute(
            select(AdvisorBrief)
            .where(AdvisorBrief.owner_id == owner_id)
            .order_by(AdvisorBrief.generated_at.desc(), AdvisorBrief.id.desc())
        )
        .scalars()
        .first()
    )


def brief_to_dict(brief: AdvisorBrief | None) -> dict[str, Any] | None:
    """Serialize an AdvisorBrief row for the Dashboard API."""
    if brief is None:
        return None
    return {
        "id": brief.id,
        "summary_text": brief.summary_text,
        "source": brief.source,
        "generated_at": brief.generated_at.isoformat() if brief.generated_at else None,
    }
