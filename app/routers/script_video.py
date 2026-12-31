import datetime as dt
import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents.pipeline import start_run
from app.asset_ops import AssetBusy, delete_asset, rendering_reason
from app.auth.deps import get_current_user
from app.channels import channel_for, channel_ref, has_token
from app.database import get_db
from app.models import ContentAsset, User
from app.pagination import paginate_items
from app.serializers import asset_to_dict
from app.studio_engine.thumbnail import generate_asset_thumbnail, generate_youtube_metadata
from app.samples import SAMPLES
from app.studio_engine import scene_plan
from app.styles import SCRIPT_VIDEO_STYLES
from app.tasks import task_check_copyright, task_extract_script_from_video, task_render_script_video, uploads
from app.worker import enqueue
from app.youtube.service import YouTubePermissionError, YouTubeService

router = APIRouter(prefix="/api/scripts", tags=["script-video"])

_SCRIPT_SOURCE_TYPES = ("script", "facecam_recording", "news_short", "video_to_script")


class ScriptVideoCreate(BaseModel):
    script_text: str = ""
    video_url: str = ""
    create_as: str = "ai_video"  # ai_video | facecam | director (save it, then `format` decides)
    format: Literal["", "ai_video", "facecam"] = ""  # with create_as director: the pipeline takes it from here
    style: str = ""
    title: str = ""
    length: str = "short"


_ALLOWED_KINDS = frozenset({"short", "long"})
_ALLOWED_EDIT_MODES = frozenset({"facecam_recording", "script", "news_short", "video_to_script"})
_ALLOWED_EDIT_STATUSES = frozenset({"draft", "queued", "done"})
_ALLOWED_VISIBILITY = frozenset({"private", "unlisted", "public"})


class ScriptUpdate(BaseModel):
    title: str | None = None
    script_text: str | None = None
    kind: str | None = None
    source_type: str | None = None
    style: str | None = None
    source_url: str | None = None
    status: str | None = None
    youtube_description: str | None = None
    youtube_tags: str | None = None
    youtube_visibility: str | None = None
    target_channel: str | None = None  # YouTube id of the channel to publish on


class YouTubeUploadPayload(BaseModel):
    visibility: str | None = None
    scheduled_for: str | None = None
    force_reupload: bool = False


def _script_item_dict(asset: ContentAsset) -> dict:
    words = len((asset.script_text or "").split())
    return {
        **asset_to_dict(asset),
        "word_count": words,
        "estimated_seconds": round((words / 150) * 60) if words else 0,
    }


def _owned_script(db: Session, user: User, asset_id: int) -> ContentAsset:
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Script not found.")
    return asset


@router.get("")
def list_scripts(
    q: str = Query(""),
    kind: str = Query("all"),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return paginated saved scripts owned by the current user."""
    assets = (
        db.execute(
            select(ContentAsset)
            .where(
                ContentAsset.owner_id == user.id,
                or_(
                    ContentAsset.script_text != "",
                    ContentAsset.source_type.in_(_SCRIPT_SOURCE_TYPES),
                ),
            )
            .order_by(ContentAsset.updated_at.desc(), ContentAsset.id.desc())
        )
        .scalars()
        .all()
    )
    active_kind = (kind or "all").strip().lower()
    if active_kind == "facecam":
        filtered = [a for a in assets if a.source_type == "facecam_recording"]
    elif active_kind == "ai_video":
        filtered = [a for a in assets if a.source_type in ("script", "news_short", "video_to_script")]
    else:
        filtered = assets

    query_text = q.strip().lower()
    if query_text:
        filtered = [
            a
            for a in filtered
            if query_text in f"{a.title} {a.script_text}".lower()
        ]

    counts = {
        "total": len(assets),
        "facecam": sum(1 for a in assets if a.source_type == "facecam_recording"),
        "ai_video": sum(1 for a in assets if a.source_type in ("script", "news_short", "video_to_script")),
    }
    scripts_page = paginate_items([_script_item_dict(a) for a in filtered], page=page, page_size=page_size)
    return {
        "scripts": scripts_page["items"],
        "scripts_page": scripts_page,
        "counts": counts,
    }


class ScenePatch(BaseModel):
    need: str | None = None
    hint: str | None = None
    asset_id: int | None = None
    clear_asset: bool = False


class PlanRequest(BaseModel):
    use_ai: bool = True


@router.get("/samples")
def list_samples(user: User = Depends(get_current_user)):
    """Starter scripts: an Hinglish step-by-step tutorial, an English tip and a Gujarati + English mix."""
    return {"samples": [{"key": k, **v} for k, v in SAMPLES.items()]}


@router.post("/samples/{key}")
def create_from_sample(key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    sample = SAMPLES.get(key)
    if sample is None:
        raise HTTPException(status_code=404, detail="Sample not found.")
    asset = ContentAsset(owner_id=user.id, title=sample["title"], kind="short", source_type="script",
                         script_text=sample["text"], style=sample["style"], status="draft")
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"script": _script_item_dict(asset)}


@router.get("/{asset_id}/scenes")
def get_scenes(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Each script line, what it should show, the attached Asset library file, and what is still missing.
    The first visit plans with quick rules; "Plan with AI" refines it."""
    asset = _owned_script(db, user, asset_id)
    plan = scene_plan.load_plan(asset)
    if not (plan or {}).get("scenes") and (asset.script_text or "").strip():
        plan = scene_plan.build_plan(db, asset, use_ai=False, keep=plan)
    return scene_plan.describe(db, plan)


@router.post("/{asset_id}/scenes/plan")
def plan_scenes(asset_id: int, payload: PlanRequest | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned_script(db, user, asset_id)
    if not (asset.script_text or "").strip():
        raise HTTPException(status_code=400, detail="Write the script first.")
    plan = scene_plan.build_plan(db, asset, use_ai=payload.use_ai if payload else True, keep=scene_plan.load_plan(asset))
    return scene_plan.describe(db, plan)


@router.put("/{asset_id}/scenes/{index}")
def update_scene(asset_id: int, index: int, payload: ScenePatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Change what one line needs, or attach / detach an Asset library file. Marks the line as your choice."""
    from app.models import MediaAsset

    asset = _owned_script(db, user, asset_id)
    plan = scene_plan.load_plan(asset)
    if plan is None or not 0 <= index < len(plan["scenes"]):
        raise HTTPException(status_code=404, detail="Scene not found. Plan the scenes first.")
    scene = plan["scenes"][index]
    if payload.need is not None:
        if payload.need not in scene_plan.NEEDS:
            raise HTTPException(status_code=400, detail="Unknown scene type.")
        scene["need"] = payload.need
    if payload.hint is not None:
        scene["hint"] = payload.hint.strip()[:200]
    if payload.clear_asset:
        scene["asset_id"] = None
    elif payload.asset_id is not None:
        media = db.get(MediaAsset, payload.asset_id)
        if media is None or media.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Asset not found.")
        scene["asset_id"] = media.id
        if scene["need"] == "none":
            scene["need"] = media.kind if media.kind in scene_plan.NEEDS else "image"
    scene["manual"] = True
    plan.pop("stale", None)
    asset.scene_media = json.dumps(plan)
    db.commit()
    return scene_plan.describe(db, scene_plan.load_plan(asset))


@router.get("/{asset_id}")
def get_script(
    asset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return one saved script with word count and duration metadata, plus its latest pipeline run
    (research brief, stage, lesson) when it was made by the pipeline."""
    from app.agents.pipeline import run_to_dict
    from app.models import PipelineRun

    asset = _owned_script(db, user, asset_id)
    run = db.execute(select(PipelineRun).where(PipelineRun.asset_id == asset.id).order_by(PipelineRun.id.desc())).scalars().first()
    run_info = None
    if run is not None:
        ck = json.loads(run.checkpoint or "{}")
        run_info = {**run_to_dict(run, asset), "research": ck.get("research"), "learn": ck.get("learn"), "publish": ck.get("publish")}
    return {"script": _script_item_dict(asset), "run": run_info}


@router.patch("/{asset_id}")
def update_script(
    asset_id: int,
    payload: ScriptUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update a saved script's text, format, creation mode, style, source URL, or status."""
    asset = _owned_script(db, user, asset_id)
    if payload.title is not None:
        cleaned_title = payload.title.strip()
        if not cleaned_title:
            raise HTTPException(status_code=400, detail="Title cannot be empty.")
        asset.title = cleaned_title[:255]
    if payload.script_text is not None:
        asset.script_text = payload.script_text.strip()
    if payload.kind is not None:
        k = payload.kind.strip().lower()
        if k not in _ALLOWED_KINDS:
            raise HTTPException(status_code=400, detail="Format must be 'short' or 'long'.")
        asset.kind = k
    if payload.source_type is not None:
        st = payload.source_type.strip().lower()
        if st not in _ALLOWED_EDIT_MODES:
            raise HTTPException(status_code=400, detail="Unsupported script mode.")
        asset.source_type = st
    if payload.style is not None:
        asset.style = payload.style.strip()[:64]
    if payload.source_url is not None:
        asset.source_url = payload.source_url.strip()[:1000]
    if payload.status is not None:
        status_val = payload.status.strip().lower()
        if status_val not in _ALLOWED_EDIT_STATUSES:
            raise HTTPException(status_code=400, detail="Status must be 'draft', 'queued', or 'done'.")
        asset.status = status_val
    if payload.youtube_description is not None:
        asset.youtube_description = payload.youtube_description.strip()[:5000]
    if payload.youtube_tags is not None:
        asset.youtube_tags = payload.youtube_tags.strip()[:500]
    if payload.youtube_visibility is not None:
        vis = payload.youtube_visibility.strip().lower()
        if vis not in _ALLOWED_VISIBILITY:
            raise HTTPException(status_code=400, detail="Visibility must be private, unlisted, or public.")
        asset.youtube_visibility = vis
    if payload.target_channel is not None and payload.target_channel != asset.target_channel:
        if asset.youtube_video_id:
            raise HTTPException(status_code=400, detail="This video is already on YouTube, so its channel can't change.")
        if payload.target_channel and channel_for(db, user.id, payload.target_channel) is None:
            raise HTTPException(status_code=400, detail="That channel is not connected.")
        asset.target_channel = payload.target_channel
    db.commit()
    db.refresh(asset)
    return {"ok": True, "script": _script_item_dict(asset)}


@router.post("/{asset_id}/thumbnail")
def generate_script_thumbnail(
    asset_id: int,
    prefer_frame: bool = Query(True),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generate or refresh the thumbnail image for a script/video asset."""
    asset = _owned_script(db, user, asset_id)
    ch = channel_for(db, user.id, asset.target_channel)
    asset.thumbnail_path = generate_asset_thumbnail(
        asset,
        channel_name=ch.channel_title if ch else "",
        prefer_video_frame=prefer_frame,
    )
    db.commit()
    db.refresh(asset)
    return {"ok": True, "script": _script_item_dict(asset)}


@router.post("/{asset_id}/generate-metadata")
def generate_script_youtube_metadata(
    asset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Auto-generate YouTube SEO title, description, and tags for a script/video asset."""
    asset = _owned_script(db, user, asset_id)
    ch = channel_for(db, user.id, asset.target_channel)
    meta = generate_youtube_metadata(asset, ch)
    if meta.get("title"):
        asset.title = meta["title"][:255]
    asset.youtube_description = meta["description"]
    asset.youtube_tags = meta["tags"]
    db.commit()
    db.refresh(asset)
    return {"ok": True, "script": _script_item_dict(asset)}


def _parse_publish_at(raw: str | None) -> dt.datetime | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    try:
        parsed = dt.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid schedule date/time format.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    utc_dt = parsed.astimezone(dt.timezone.utc)
    if utc_dt <= dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2):
        raise HTTPException(status_code=400, detail="Scheduled publish time must be in the future.")
    return utc_dt


@router.post("/{asset_id}/upload-youtube")
def upload_script_to_youtube(
    asset_id: int,
    payload: YouTubeUploadPayload | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload (or schedule via publishAt) a rendered video + thumbnail + SEO metadata to YouTube."""
    asset = _owned_script(db, user, asset_id)
    video_file = Path(asset.output_path) if asset.output_path else None
    if video_file is None or not video_file.exists() or video_file.stat().st_size == 0:
        raise HTTPException(status_code=400, detail="Render or record a video file before uploading to YouTube.")

    channel = channel_for(db, user.id, asset.target_channel)
    if not has_token(channel):
        raise HTTPException(status_code=400, detail="Connect your YouTube channel in Settings before uploading.")

    publish_dt = _parse_publish_at(payload.scheduled_for if payload else None)
    vis = (payload.visibility if payload and payload.visibility else asset.youtube_visibility or "private").strip().lower()
    if vis not in _ALLOWED_VISIBILITY:
        raise HTTPException(status_code=400, detail="Visibility must be private, unlisted, or public.")
    if publish_dt is not None:
        vis = "private"  # YouTube requires private until publishAt
    force_reupload = bool(payload and payload.force_reupload)
    if asset.youtube_video_id and publish_dt is None and not force_reupload:
        raise HTTPException(status_code=409, detail="This video is already on YouTube. Uploading it again makes a second copy.")
    task_check_copyright(asset.id)  # always again: the file or its music may have changed since the last check
    db.expire_all()
    check = asset.copyright_check
    if check is None or check.status != "clear":
        raise HTTPException(status_code=400, detail=f"Fix this before uploading: {check.details if check else 'the copyright check did not run.'}")
    asset.youtube_visibility = vis

    if not asset.thumbnail_path or not Path(asset.thumbnail_path).exists():
        asset.thumbnail_path = generate_asset_thumbnail(asset, channel_name=channel.channel_title or "")
    if not (asset.youtube_description or "").strip() or not (asset.youtube_tags or "").strip():
        meta = generate_youtube_metadata(asset, channel)
        asset.youtube_description = asset.youtube_description or meta["description"]
        asset.youtube_tags = asset.youtube_tags or meta["tags"]

    tags_list = [t.strip() for t in re.split(r"[,\n]+", asset.youtube_tags or "") if t.strip()]
    thumb_path = Path(asset.thumbnail_path) if asset.thumbnail_path else None
    db.commit()  # an upload can take minutes; do not keep the database locked meanwhile
    if not uploads.start(asset_id):
        raise HTTPException(status_code=409, detail="This video is already being uploaded to YouTube. Wait for it to finish.")
    try:
        svc = YouTubeService(channel, db)
        if publish_dt is not None and asset.youtube_video_id and not force_reupload:
            svc.schedule_existing_video(asset.youtube_video_id, publish_dt)
            video_id = asset.youtube_video_id
        else:
            video_id = svc.upload_video(
                video_file,
                title=asset.title,
                description=asset.youtube_description,
                tags=tags_list,
                privacy_status=vis,
                publish_at=publish_dt,
                thumbnail_path=thumb_path,
            )
    except YouTubePermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        if not asset.youtube_video_id:  # a failed reschedule leaves the earlier upload and its date in place
            asset.upload_status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail=f"YouTube upload failed: {exc}") from exc
    finally:
        uploads.finish(asset_id)

    asset.youtube_video_id = video_id
    asset.target_channel = asset.target_channel or channel_ref(channel)  # cancelling and stats must reach this same channel
    asset.schedule_mode = "youtube"
    if publish_dt is not None:
        asset.scheduled_for = publish_dt
        asset.upload_status = "scheduled"
    else:
        asset.upload_status = "uploaded"
        if asset.uploaded_at is None:
            asset.uploaded_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    db.refresh(asset)
    return {
        "ok": True,
        "youtube_video_id": video_id,
        "youtube_watch_url": f"https://www.youtube.com/watch?v={video_id}",
        "scheduled_for": asset.scheduled_for.isoformat() if asset.scheduled_for else None,
        "script": _script_item_dict(asset),
    }


@router.post("/{asset_id}/queue-ai")
def queue_script_ai_render(
    asset_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Switch a script to AI video mode and queue rendering in the background."""
    asset = _owned_script(db, user, asset_id)
    if not (asset.script_text or "").strip():
        raise HTTPException(status_code=400, detail="Add script text before rendering.")
    if reason := rendering_reason(db, asset):
        raise HTTPException(status_code=409, detail=reason)
    asset.source_type = "script"
    asset.style = asset.style or next(iter(SCRIPT_VIDEO_STYLES))
    asset.status = "queued"
    asset.error = ""
    db.commit()
    db.refresh(asset)
    enqueue(task_render_script_video, asset.id, heavy=True)
    return {"ok": True, "script": _script_item_dict(asset)}


@router.delete("/{asset_id}")
def delete_script(
    asset_id: int,
    delete_files: bool = Query(False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete a saved script asset (and, with delete_files, its video folder)."""
    asset = _owned_script(db, user, asset_id)
    try:
        delete_asset(db, asset, delete_files=delete_files)
    except AssetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True}


@router.post("")
def create_script_video(
    payload: ScriptVideoCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    script_text = payload.script_text.strip()
    video_url = payload.video_url.strip()
    if not script_text and not video_url:
        raise HTTPException(status_code=400, detail="Provide a script, or a reference video URL to extract one from.")

    if not script_text:
        asset = ContentAsset(
            owner_id=user.id,
            title=payload.title.strip() or "Script from video",
            kind="short",
            source_type="video_to_script",
            source_url=video_url,
            target_output="" if payload.create_as == "director" else payload.create_as,
            status="queued",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        if payload.format:  # the run extracts the script itself, then makes the video
            start_run(db, user.id, asset_id=asset.id, fmt=payload.format)
            return {"asset": asset_to_dict(asset), "next_view": "pipeline"}
        enqueue(task_extract_script_from_video, asset.id)
        return {"asset": asset_to_dict(asset), "next_view": "dashboard"}

    if payload.create_as == "director":
        asset = ContentAsset(owner_id=user.id, title=payload.title.strip() or " ".join(script_text.split()[:7])[:80], kind="short",
                             source_type="script", script_text=script_text, status="draft")
        db.add(asset)
        db.commit()
        db.refresh(asset)
        if payload.format == "ai_video":
            start_run(db, user.id, asset_id=asset.id, fmt="ai_video")
            return {"asset": asset_to_dict(asset), "next_view": "pipeline"}
        return {"asset": asset_to_dict(asset), "next_view": "director"}

    if payload.create_as == "facecam":
        asset = ContentAsset(
            owner_id=user.id,
            title=payload.title.strip() or "Facecam short",
            kind="short",
            source_type="facecam_recording",
            script_text=script_text,
            status="draft",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        return {"asset": asset_to_dict(asset), "next_view": "record"}

    kind = (payload.length or "short").strip().lower()
    if kind not in _ALLOWED_KINDS:
        raise HTTPException(status_code=400, detail="Length must be 'short' or 'long'.")
    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip() or f"Script {kind}",
        kind=kind,
        source_type="script",
        script_text=script_text,
        style=payload.style or next(iter(SCRIPT_VIDEO_STYLES)),
        status="queued",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    enqueue(task_render_script_video, asset.id, heavy=True)
    return {"asset": asset_to_dict(asset), "next_view": "dashboard"}
