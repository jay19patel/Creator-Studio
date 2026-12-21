"""JSON serialization helpers for the desktop sidecar API."""

from __future__ import annotations

from app.models import BackgroundJob, ContentAsset, NewsIdea, VideoComment, YouTubeVideo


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
        "error": asset.error,
        "output_path": asset.output_path,
        "drive_file_id": asset.drive_file_id,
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


def idea_to_dict(idea: NewsIdea) -> dict:
    return {
        "id": idea.id,
        "title": idea.title,
        "summary": idea.summary,
        "source_url": idea.source_url,
        "category": idea.category,
        "source_kind": idea.source_kind,
        "status": idea.status,
        "created_at": idea.created_at.isoformat() if idea.created_at else None,
    }


def job_to_dict(job: BackgroundJob) -> dict:
    return {
        "id": job.id,
        "task_name": job.task_name,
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
