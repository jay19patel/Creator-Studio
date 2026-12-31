"""JSON serialization helpers for the desktop sidecar API."""

from __future__ import annotations

from pathlib import Path

from app.models import BackgroundJob, ContentAsset, VideoComment, YouTubeChannel, YouTubeVideo
from app.youtube.service import build_youtube_studio_url


def channel_profile_to_dict(channel: YouTubeChannel) -> dict:
    """Serialize a linked YouTube channel's identity for the sidebar and status views."""
    channel_id = channel.channel_id or ""
    return {
        "id": channel.id,
        "channel_id": channel_id,
        "channel_title": channel.channel_title,
        "thumbnail_url": channel.thumbnail_url or "",
        "studio_url": build_youtube_studio_url(channel_id),
        "last_synced_at": channel.last_synced_at.isoformat() if channel.last_synced_at else None,
        "signin_expired": bool(channel.signin_expired),
        "is_syncing": not channel_id or channel_id.startswith("pending-"),
    }


def compute_pipeline_stage(asset: ContentAsset) -> str:
    """Return a clear lifecycle stage: uploaded | scheduled | processing | copyright_check | ready_to_upload | draft."""
    if asset.upload_status == "uploaded":
        return "uploaded"
    if asset.upload_status == "scheduled" and asset.scheduled_for is not None:
        return "scheduled"
    if asset.status in ("queued", "processing"):
        return "processing"
    has_file = bool(asset.output_path and Path(asset.output_path).exists() and Path(asset.output_path).stat().st_size > 0)
    cc = asset.copyright_check
    if has_file:
        if cc is not None and cc.status == "clear":
            return "ready_to_upload"
        return "copyright_check"
    return "draft"


def asset_to_dict(asset: ContentAsset) -> dict:
    cc = asset.copyright_check
    return {
        "id": asset.id,
        "title": asset.title,
        "kind": asset.kind,
        "source_type": asset.source_type,
        "source_url": asset.source_url,
        "script_text": asset.script_text,
        "style": asset.style,
        "target_output": asset.target_output,
        "status": asset.status,
        "pipeline_stage": compute_pipeline_stage(asset),
        "error": asset.error,
        "output_path": asset.output_path,
        "thumbnail_path": asset.thumbnail_path or "",
        "youtube_description": asset.youtube_description or "",
        "youtube_tags": asset.youtube_tags or "",
        "youtube_visibility": asset.youtube_visibility or "private",
        "scheduled_for": asset.scheduled_for.isoformat() if asset.scheduled_for else None,
        "upload_status": asset.upload_status or "not_scheduled",
        "schedule_mode": asset.schedule_mode or "local",
        "youtube_video_id": asset.youtube_video_id or "",
        "target_channel": asset.target_channel or "",
        "youtube_watch_url": f"https://www.youtube.com/watch?v={asset.youtube_video_id}" if asset.youtube_video_id else "",
        "uploaded_at": asset.uploaded_at.isoformat() if asset.uploaded_at else None,
        "created_at": asset.created_at.isoformat() if asset.created_at else None,
        "updated_at": asset.updated_at.isoformat() if asset.updated_at else None,
        "copyright_check": {
            "status": cc.status,
            "details": cc.details,
            "checked_at": cc.checked_at.isoformat() if cc.checked_at else None,
        }
        if cc
        else None,
    }


TASK_LABELS = {
    "cut_shorts_from_youtube": "Cutting Shorts from a video",
    "regenerate_video": "Remaking a video",
    "render_script_video": "Rendering AI video",
    "extract_script_from_video": "Writing a script from a video",
    "generate_pdf_report": "Making a PDF pack",
    "process_facecam_recording": "Editing your facecam video",
    "check_copyright": "Copyright check",
    "sync_youtube_channel": "Syncing YouTube channel",
    "refresh_channel_banner": "Refreshing channel banner",
    "advisor_review": "Studio advisor review",
    "refresh_ideas": "Finding new video ideas",
    "write_plan": "Planning your videos",
    "pipeline_research": "Pipeline · Research",
    "pipeline_script": "Pipeline · Script",
    "pipeline_production": "Pipeline · Making the video",
    "pipeline_review": "Pipeline · Review",
    "pipeline_publish": "Pipeline · Publishing",
    "pipeline_learn": "Pipeline · Learning from stats",
}


def task_label(task_name: str) -> str:
    return TASK_LABELS.get(task_name, task_name.replace("_", " ").capitalize())


def job_to_dict(job: BackgroundJob) -> dict:
    return {
        "id": job.id,
        "task_name": job.task_name,
        "label": task_label(job.task_name),
        "related_kind": job.related_kind,
        "related_id": job.related_id,
        "status": job.status,
        "error": job.error,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def video_to_dict(video: YouTubeVideo) -> dict:
    return {
        "id": video.id,
        "video_id": video.video_id,
        "title": video.title,
        "thumbnail_url": video.thumbnail_url,
        "published_at": video.published_at.isoformat() if video.published_at else None,
        "duration_seconds": video.duration_seconds,
        "view_count": video.view_count,
        "like_count": video.like_count,
        "comment_count": video.comment_count,
        "content_tag": video.content_tag or "untagged",
        "synced_comments_count": len(video.comments),
    }


def comment_to_dict(comment: VideoComment) -> dict:
    return {
        "id": comment.id,
        "author": comment.author,
        "text": comment.text,
        "like_count": comment.like_count,
        "published_at": comment.published_at.isoformat() if comment.published_at else None,
    }
