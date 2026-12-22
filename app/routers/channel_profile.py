"""Manage, analyze, and push YouTube channel profile/branding updates."""

from __future__ import annotations

import datetime as dt
import json
import logging
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app import asset_library, banner_studio
from app.auth.deps import get_current_user
from app.banner_generator import ALLOWED_BANNER_ROTATION_DAYS, BANNER_THEMES, pick_next_theme
from app.channel_analysis import (
    SUPPORTED_SECTIONS,
    analyze_channel_profile,
    derive_default_focus_topics,
    format_keywords_for_youtube,
    generate_ai_channel_suggestions,
    generate_full_brand_kit,
    get_channel_focus_topics,
    parse_sections_json,
    regenerate_channel_section,
)
from app.config import get_settings
from app.database import get_db
from app.date_filters import as_utc
from app.models import User, YouTubeChannel
from app.tasks import is_banner_refresh_active, task_refresh_channel_banner, task_refresh_channel_profile
from app.worker import enqueue
from app.youtube.service import (
    YouTubePermissionError,
    YouTubeService,
    apply_channel_profile_info,
    build_youtube_studio_url,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/channel-profile", tags=["channel-profile"])

_ALLOWED_BANNER_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
_MAX_BANNER_BYTES = 6 * 1024 * 1024  # YouTube's banner file limit is 6 MB


_PROFILE_AUTO_SYNC_ATTEMPTED: set[int] = set()


class ProfileUpdatePayload(BaseModel):
    channel_title: str | None = None
    description: str | None = None
    keywords: str | None = None
    default_language: str | None = None
    country: str | None = None
    banner_rotation_days: int | None = None
    banner_tagline: str | None = None
    focus_topics: list[str] | None = None


class BrandRegeneratePayload(BaseModel):
    niche: str = ""
    audience: str = ""
    tagline: str = ""
    style: str = "tech_blue"


class BannerSchedulePayload(BaseModel):
    banner_rotation_days: int
    banner_tagline: str | None = None


class SectionRegeneratePayload(BaseModel):
    section: str
    current_value: str = ""
    feedback: str = ""


class FocusTopicsPayload(BaseModel):
    topics: list[str] = []
    reset_to_default: bool = False


def _owned_channel(db: Session, user: User, channel_db_id: int) -> YouTubeChannel:
    channel = db.get(YouTubeChannel, channel_db_id)
    if channel is None or channel.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Channel not found.")
    return channel


def _serialize_channel_profile(channel: YouTubeChannel, db: Session | None = None) -> dict[str, Any]:
    rotation_days = int(channel.banner_rotation_days or 0)
    next_theme_key, _ = pick_next_theme(int(channel.banner_theme_index or 0))
    last_banner = as_utc(channel.banner_last_updated_at)
    next_update_iso = None
    if rotation_days > 0:
        base_dt = last_banner or dt.datetime.now(dt.timezone.utc)
        next_update_iso = (base_dt + dt.timedelta(days=rotation_days)).isoformat()

    active_topics = get_channel_focus_topics(channel)
    default_topics = derive_default_focus_topics(channel)

    return {
        "id": channel.id,
        "channel_id": channel.channel_id,
        "channel_title": channel.channel_title,
        "handle": channel.handle or "",
        "thumbnail_url": channel.thumbnail_url or "",
        "banner_url": channel.banner_url or "",
        "description": channel.description or "",
        "keywords": channel.keywords or "",
        "default_language": channel.default_language or "",
        "country": channel.country or "",
        "subscriber_count": int(channel.subscriber_count or 0),
        "channel_view_count": int(channel.channel_view_count or 0),
        "channel_video_count": int(channel.channel_video_count or 0),
        "sections": parse_sections_json(channel.sections_json),
        "studio_url": build_youtube_studio_url(channel.channel_id),
        "profile_synced_at": channel.profile_synced_at.isoformat() if channel.profile_synced_at else None,
        "banner_rotation_days": rotation_days,
        "banner_rotation_options": list(ALLOWED_BANNER_ROTATION_DAYS),
        "banner_theme_index": int(channel.banner_theme_index or 0),
        "banner_next_theme_key": next_theme_key,
        "banner_next_theme_label": BANNER_THEMES[next_theme_key]["label"],
        "banner_tagline": channel.banner_tagline or "",
        "banner_last_updated_at": last_banner.isoformat() if last_banner else None,
        "next_banner_update_at": next_update_iso,
        "banner_refresh_running": is_banner_refresh_active(channel.id),
        "focus_topics": active_topics,
        "focus_topics_is_custom": bool((channel.focus_topics or "").strip()),
        "default_focus_topics": default_topics,
        "analysis": analyze_channel_profile(channel),
    }


def _apply_local_updates(channel: YouTubeChannel, payload: ProfileUpdatePayload) -> None:
    if payload.channel_title is not None and payload.channel_title.strip():
        channel.channel_title = payload.channel_title.strip()[:255]
    if payload.description is not None:
        channel.description = payload.description.strip()[:1000]
    if payload.keywords is not None:
        channel.keywords = format_keywords_for_youtube(payload.keywords)
    if payload.default_language is not None:
        channel.default_language = payload.default_language.strip()[:32]
    if payload.country is not None:
        channel.country = payload.country.strip().upper()[:16]
    if payload.banner_rotation_days is not None and payload.banner_rotation_days in ALLOWED_BANNER_ROTATION_DAYS:
        channel.banner_rotation_days = payload.banner_rotation_days
    if payload.banner_tagline is not None:
        channel.banner_tagline = payload.banner_tagline.strip()[:120]
    if payload.focus_topics is not None:
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in payload.focus_topics:
            term = str(raw).strip(" ,;").lower()
            if len(term) < 2 or term in seen:
                continue
            seen.add(term)
            cleaned.append(term)
            if len(cleaned) >= 24:
                break
        channel.focus_topics = ", ".join(cleaned)


@router.get("")
def list_channel_profiles(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return local-DB branding, sections, and content-alignment analysis for linked channels."""
    channels = (
        db.execute(
            select(YouTubeChannel)
            .where(YouTubeChannel.owner_id == user.id)
            .order_by(YouTubeChannel.connected_at.asc(), YouTubeChannel.id.asc())
        )
        .scalars()
        .all()
    )
    return {
        "channels": [_serialize_channel_profile(c, db=db) for c in channels],
        "has_llm": bool(get_settings().llm_model),
        "auto_syncing": _maybe_auto_sync_profiles(channels),
    }


def _maybe_auto_sync_profiles(channels: list[YouTubeChannel]) -> bool:
    """Enqueue a one-time profile sync for channels linked before branding columns existed."""
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        return False
    queued = False
    for ch in channels:
        if ch.profile_synced_at is not None:
            continue
        if not (ch.access_token_enc or ch.refresh_token_enc):
            continue
        if ch.id in _PROFILE_AUTO_SYNC_ATTEMPTED:
            continue
        _PROFILE_AUTO_SYNC_ATTEMPTED.add(ch.id)
        enqueue(task_refresh_channel_profile, ch.id)
        queued = True
    return queued


@router.post("/{channel_db_id}/sync")
def sync_channel_profile(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Pull live channel branding, description, banner, keywords, stats, and sections from YouTube."""
    channel = _owned_channel(db, user, channel_db_id)
    try:
        svc = YouTubeService(channel, db)
        info = svc.fetch_my_channel()
        if not info:
            raise HTTPException(status_code=404, detail="YouTube returned no channel for these credentials.")
        sections = svc.fetch_channel_sections()
        apply_channel_profile_info(channel, info, sections=sections)
        db.commit()
        db.refresh(channel)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("channel_profile_sync_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Could not sync channel profile from YouTube: {exc}") from exc
    return {"ok": True, "profile": _serialize_channel_profile(channel)}


@router.post("/{channel_db_id}/save")
def save_channel_profile_local(
    channel_db_id: int,
    payload: ProfileUpdatePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save branding edits locally without pushing to YouTube."""
    channel = _owned_channel(db, user, channel_db_id)
    _apply_local_updates(channel, payload)
    db.commit()
    db.refresh(channel)
    return {"ok": True, "pushed": False, "profile": _serialize_channel_profile(channel)}


@router.post("/{channel_db_id}/push")
def save_and_push_channel_profile(
    channel_db_id: int,
    payload: ProfileUpdatePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save branding edits locally AND push them live to YouTube brandingSettings."""
    channel = _owned_channel(db, user, channel_db_id)
    previous_title = channel.channel_title
    _apply_local_updates(channel, payload)
    db.commit()
    db.refresh(channel)

    title_changed = bool(
        payload.channel_title is not None
        and payload.channel_title.strip()
        and payload.channel_title.strip() != (previous_title or "").strip()
    )
    try:
        svc = YouTubeService(channel, db)
        svc.update_channel_branding(
            description=channel.description,
            keywords=channel.keywords,
            title=payload.channel_title if title_changed else None,
            default_language=channel.default_language,
            country=channel.country,
        )
        info = svc.fetch_my_channel()
        if info:
            sections = svc.fetch_channel_sections()
            apply_channel_profile_info(channel, info, sections=sections)
            db.commit()
            db.refresh(channel)
    except YouTubePermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("channel_profile_push_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail=f"Saved locally, but YouTube update failed: {exc}",
        ) from exc

    return {"ok": True, "pushed": True, "profile": _serialize_channel_profile(channel, db=db)}


def _validate_banner_image_bytes(data: bytes) -> tuple[str, str]:
    """Verify real image magic bytes via Pillow and return `(mime_type, suffix)`."""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data)) as img:
            fmt = (img.format or "").upper()
            img.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(status_code=400, detail="Selected file is not a valid image.") from exc
    mapping = {
        "JPEG": ("image/jpeg", ".jpg"),
        "PNG": ("image/png", ".png"),
        "WEBP": ("image/webp", ".webp"),
    }
    if fmt not in mapping:
        raise HTTPException(status_code=400, detail="Banner must be a JPG, PNG, or WebP image.")
    return mapping[fmt]


@router.post("/{channel_db_id}/banner")
def upload_banner(
    channel_db_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload a banner image to YouTube (runs in FastAPI threadpool to avoid blocking asyncio)."""
    channel = _owned_channel(db, user, channel_db_id)
    try:
        data = file.file.read(_MAX_BANNER_BYTES + 1)
    finally:
        file.file.close()
    if len(data) > _MAX_BANNER_BYTES:
        raise HTTPException(status_code=400, detail="Banner image must be 6 MB or smaller (YouTube limit).")
    if not data:
        raise HTTPException(status_code=400, detail="Selected image file is empty.")

    mime, suffix = _validate_banner_image_bytes(data)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
        svc = YouTubeService(channel, db)
        banner_url = svc.upload_channel_banner(tmp_path, mime)
        svc.update_channel_branding(banner_url=banner_url)
        channel.banner_url = banner_url
        channel.banner_last_updated_at = dt.datetime.now(dt.timezone.utc)
        db.commit()
        db.refresh(channel)
    except YouTubePermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("channel_banner_upload_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Banner upload failed: {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return {"ok": True, "profile": _serialize_channel_profile(channel)}


class BannerDesign(BaseModel):
    style: dict[str, Any] | None = None
    title: str | None = None
    tagline: str | None = None


def _design(db: Session, channel: YouTubeChannel, payload: BannerDesign) -> tuple[dict[str, Any], str, str]:
    try:
        style = banner_studio.validate_style(db, channel.owner_id, {**banner_studio.load_style(channel), **(payload.style or {})})
    except banner_studio.BannerStyleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    title = (payload.title if payload.title is not None else channel.channel_title or "").strip()[:42]
    tagline = (payload.tagline if payload.tagline is not None else channel.banner_tagline or "").strip()[:64]
    return style, title, tagline


@router.get("/{channel_db_id}/banner-studio")
def banner_studio_options(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Saved banner style + every theme, font (built in + your uploads), background and logo to choose from."""
    from PIL import features

    channel = _owned_channel(db, user, channel_db_id)
    return {
        "style": banner_studio.load_style(channel),
        "title": channel.channel_title,
        "tagline": channel.banner_tagline or "",
        "handle": channel.handle or "",
        "indic_text_ok": bool(features.check("raqm")),
        **banner_studio.options(db, user.id),
    }


@router.put("/{channel_db_id}/banner-style")
def save_banner_style(channel_db_id: int, payload: BannerDesign, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Save the style used by the Banner studio and by scheduled banner rotation."""
    channel = _owned_channel(db, user, channel_db_id)
    style, _title, tagline = _design(db, channel, payload)
    channel.banner_style = json.dumps(style)
    if payload.tagline is not None:
        channel.banner_tagline = tagline
    db.commit()
    return {"ok": True, "style": style}


@router.post("/{channel_db_id}/banner-preview")
def banner_preview(channel_db_id: int, payload: BannerDesign, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A 1280x720 JPEG of exactly what Publish would send (nothing is saved or uploaded)."""
    channel = _owned_channel(db, user, channel_db_id)
    style, title, tagline = _design(db, channel, payload)
    path, _bg = banner_studio.render(db, channel, style=style, title=title, tagline=tagline, preview=True)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/{channel_db_id}/banner-publish")
def banner_publish(channel_db_id: int, payload: BannerDesign, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Render the full 2560x1440 banner, upload it to YouTube, and save this style for future rotations."""
    channel = _owned_channel(db, user, channel_db_id)
    style, title, tagline = _design(db, channel, payload)
    path, background = banner_studio.render(db, channel, style=style, title=title, tagline=tagline)
    try:
        svc = YouTubeService(channel, db)
        banner_url = svc.upload_channel_banner(path, "image/png")
        svc.update_channel_branding(banner_url=banner_url)
    except YouTubePermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("banner_publish_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Banner upload failed: {exc}") from exc
    channel.banner_url = banner_url
    channel.banner_last_updated_at = dt.datetime.now(dt.timezone.utc)
    channel.banner_style = json.dumps(style)
    channel.banner_tagline = tagline
    if background is not None:
        asset_library.mark_used(db, [background])
    db.commit()
    db.refresh(channel)
    return {"ok": True, "file": str(path), "profile": _serialize_channel_profile(channel)}


@router.post("/{channel_db_id}/suggest")
def suggest_channel_copy(channel_db_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Generate AI-suggested description and keywords from the channel's synced videos."""
    channel = _owned_channel(db, user, channel_db_id)
    if not get_settings().llm_model:
        raise HTTPException(status_code=400, detail="Select an AI model in Settings first to use AI suggestions.")
    try:
        suggestion = generate_ai_channel_suggestions(channel)
    except Exception as exc:
        logger.warning("channel_ai_suggest_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
        raise HTTPException(status_code=502, detail=f"AI suggestion failed: {exc}") from exc
    return {"ok": True, "suggestion": suggestion}


@router.post("/{channel_db_id}/regenerate")
def regenerate_channel_brand(
    channel_db_id: int,
    payload: BrandRegeneratePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generate a cohesive brand kit (title, tagline, SEO description, keywords) from channel data."""
    channel = _owned_channel(db, user, channel_db_id)
    kit = generate_full_brand_kit(
        channel,
        niche=payload.niche,
        audience=payload.audience,
        tagline=payload.tagline,
        style=payload.style,
    )
    return {"ok": True, "brand": kit}


@router.post("/{channel_db_id}/banner-schedule")
def update_banner_schedule(
    channel_db_id: int,
    payload: BannerSchedulePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save the periodic banner auto-refresh schedule for a linked YouTube channel."""
    channel = _owned_channel(db, user, channel_db_id)
    if payload.banner_rotation_days not in ALLOWED_BANNER_ROTATION_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"Banner rotation interval must be one of: {', '.join(str(d) for d in ALLOWED_BANNER_ROTATION_DAYS)} days.",
        )
    channel.banner_rotation_days = payload.banner_rotation_days
    if payload.banner_tagline is not None:
        channel.banner_tagline = payload.banner_tagline.strip()[:120]
    db.commit()
    db.refresh(channel)
    return {"ok": True, "profile": _serialize_channel_profile(channel)}


@router.post("/{channel_db_id}/banner-refresh-now")
def trigger_banner_refresh_now(
    channel_db_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Queue the headless banner rotation background job immediately."""
    channel = _owned_channel(db, user, channel_db_id)
    if is_banner_refresh_active(channel.id):
        return {"ok": True, "already_running": True}
    enqueue(task_refresh_channel_banner, channel.id)
    return {"ok": True, "already_running": False}


@router.post("/{channel_db_id}/regenerate-section")
def regenerate_single_section(
    channel_db_id: int,
    payload: SectionRegeneratePayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Regenerate one Content Alignment Analysis section with optional user feedback."""
    channel = _owned_channel(db, user, channel_db_id)
    section_key = payload.section.strip().lower()
    if section_key not in SUPPORTED_SECTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported section '{payload.section}'. Expected one of: {', '.join(SUPPORTED_SECTIONS)}.",
        )
    result = regenerate_channel_section(
        channel,
        section=section_key,
        current_value=payload.current_value,
        feedback=payload.feedback,
    )
    return {"ok": True, "result": result}


@router.post("/{channel_db_id}/focus-topics")
def save_focus_topics(
    channel_db_id: int,
    payload: FocusTopicsPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save or reset the niche focus topics used to personalize Sources & Ideas."""
    channel = _owned_channel(db, user, channel_db_id)
    if payload.reset_to_default:
        channel.focus_topics = ""
    else:
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in payload.topics:
            term = str(raw).strip(" ,;")
            key = term.lower()
            if len(term) < 2 or key in seen:
                continue
            seen.add(key)
            cleaned.append(key)
            if len(cleaned) >= 24:
                break
        channel.focus_topics = ", ".join(cleaned)
    db.commit()
    db.refresh(channel)
    return {"ok": True, "profile": _serialize_channel_profile(channel, db=db)}
