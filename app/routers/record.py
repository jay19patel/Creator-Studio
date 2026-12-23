from __future__ import annotations

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents.pipeline import make_video
from app.auth.deps import get_current_user
from app.database import get_db
from app.media_store import asset_dir
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.studio_engine import director
from app.tasks import task_process_facecam_recording
from app.worker import enqueue

router = APIRouter(prefix="/api/record", tags=["record"])

MAX_RECORDING_BYTES = 500 * 1024 * 1024  # 500 MB safety cap
_UPLOAD_CHUNK_BYTES = 1024 * 1024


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
    return {"asset": asset_to_dict(asset), "lines": director.teleprompter_lines(asset)}


@router.post("/{asset_id}/upload")
def upload_recording(
    asset_id: int,
    video: UploadFile,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stream a recording (from the teleprompter, or a video file the user already has) to disk, 500 MB cap.
    It is always named recording.webm; FFmpeg reads the real format from the content."""
    asset = _owned_draft(db, user, asset_id)
    if asset.status in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="The last recording is still being edited. Wait for it to finish.")
    folder = asset_dir(asset.id, asset.title, "Recordings")
    if asset.script_text:
        (folder / "script.txt").write_text(asset.script_text, encoding="utf-8")
    target = folder / "recording.webm"
    tmp_target = folder / ".recording.tmp.webm"
    written = 0
    try:
        with tmp_target.open("wb") as out:
            while chunk := video.file.read(_UPLOAD_CHUNK_BYTES):
                written += len(chunk)
                if written > MAX_RECORDING_BYTES:
                    raise HTTPException(status_code=413, detail="Recording exceeds the 500 MB upload limit.")
                out.write(chunk)
        if written == 0:
            raise HTTPException(status_code=400, detail="empty recording")
        tmp_target.replace(target)
    except Exception:
        tmp_target.unlink(missing_ok=True)
        raise
    finally:
        video.file.close()
    asset.output_path = str(target)
    asset.status = "queued"
    db.commit()
    db.refresh(asset)
    if director.info(asset).get("format") == "facecam":
        try:
            make_video(db, asset)
        except ValueError as exc:
            asset.status = "draft"
            db.commit()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    else:
        enqueue(task_process_facecam_recording, asset.id, heavy=True)
    return {"asset": asset_to_dict(asset)}
