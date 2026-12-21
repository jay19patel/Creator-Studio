from __future__ import annotations

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.media_store import save_recording
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.tasks import task_process_facecam_recording
from app.worker import enqueue

router = APIRouter(prefix="/api/record", tags=["record"])


class RecordingCreate(BaseModel):
    title: str = ""
    script_text: str


@router.post("")
def create_recording(payload: RecordingCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    script = payload.script_text.strip()
    if not script:
        raise HTTPException(status_code=400, detail="Script text is required.")
    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip() or "Facecam short",
        kind="short",
        source_type="facecam_recording",
        script_text=script,
        status="draft",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"asset": asset_to_dict(asset)}


def _owned_draft(db: Session, user: User, asset_id: int) -> ContentAsset:
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id or asset.source_type != "facecam_recording":
        raise HTTPException(status_code=404)
    return asset


@router.get("/{asset_id}")
def get_recording_session(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned_draft(db, user, asset_id)
    return {"asset": asset_to_dict(asset)}


@router.post("/{asset_id}/upload")
def upload_recording(
    asset_id: int,
    video: UploadFile,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    asset = _owned_draft(db, user, asset_id)
    data = video.file.read()
    if not data:
        raise HTTPException(status_code=400, detail="empty recording")
    asset.output_path = save_recording(asset.id, data, asset.title, asset.script_text)
    asset.status = "queued"
    db.commit()
    db.refresh(asset)
    enqueue(task_process_facecam_recording, asset.id)
    return {"asset": asset_to_dict(asset)}
