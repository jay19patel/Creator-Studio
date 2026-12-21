from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.styles import SCRIPT_VIDEO_STYLES
from app.tasks import task_extract_script_from_video, task_render_script_video
from app.worker import enqueue

router = APIRouter(prefix="/api/scripts", tags=["script-video"])


class ScriptVideoCreate(BaseModel):
    script_text: str = ""
    video_url: str = ""
    create_as: str = "ai_video"  # ai_video | facecam
    style: str = ""
    title: str = ""
    length: str = "long"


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
            target_output=payload.create_as,
            status="queued",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        enqueue(task_extract_script_from_video, asset.id)
        return {"asset": asset_to_dict(asset), "next_view": "dashboard"}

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

    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip() or "Script video",
        kind="short" if payload.length == "short" else "long",
        source_type="script",
        script_text=script_text,
        style=payload.style or next(iter(SCRIPT_VIDEO_STYLES)),
        status="queued",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    enqueue(task_render_script_video, asset.id)
    return {"asset": asset_to_dict(asset), "next_view": "dashboard"}
