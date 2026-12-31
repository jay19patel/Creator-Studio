from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Form, UploadFile
from pydantic import BaseModel, Field, Json
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents.pipeline import make_video
from app.auth.deps import get_current_user
from app.database import get_db
from app.media_store import asset_dir, save_cuts
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.studio_engine import director, voice_track
from app.studio_engine.narrator import detect_language
from app.tasks import task_process_facecam_recording
from app.worker import enqueue

router = APIRouter(prefix="/api/record", tags=["record"])

MAX_RECORDING_BYTES = 500 * 1024 * 1024  # 500 MB safety cap
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_MAX_AUDIO_BYTES = 60 * voice_track.RATE * 2  # one minute per request; the page sends about 4 a second

# The take being recorded now, as (asset id, listener). One desktop user records one take at a time.
_take: tuple[int, voice_track.Listener] | None = None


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
    return {"asset": asset_to_dict(asset), "lines": director.teleprompter_lines(asset),
            "voice_language": detect_language(asset.script_text)}


class ListenStart(BaseModel):
    language: Literal["hi", "gu", "en"]


@router.post("/{asset_id}/listen/start")
def start_listening(asset_id: int, payload: ListenStart, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Get ready to follow a new take. The first call for a language downloads its voice model."""
    global _take
    asset = _owned_draft(db, user, asset_id)
    lines = [line["text"] for line in director.teleprompter_lines(asset)]
    db.rollback()  # the download can take a minute: don't hold a database connection
    try:
        _take = (asset_id, voice_track.Listener(voice_track.load_model(payload.language), lines))
    except voice_track.VoiceTrackError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True}


def _listener(asset_id: int) -> voice_track.Listener:
    if _take is None or _take[0] != asset_id:
        raise HTTPException(status_code=409, detail="Voice following is not running for this script.")
    return _take[1]


@router.post("/{asset_id}/listen")
def listen(
    asset_id: int,
    at: float,
    pcm: Annotated[bytes, Body(media_type="application/octet-stream")],
    move_to: int | None = None,
    _user: User = Depends(get_current_user),
):
    """The next piece of microphone audio (16 kHz mono PCM). Returns how many script words are said."""
    listener = _listener(asset_id)
    if len(pcm) > _MAX_AUDIO_BYTES or len(pcm) % 2 or not -5 <= at <= 4 * 3600:
        raise HTTPException(status_code=400, detail="Bad audio data.")
    return listener.feed(pcm, at, move_to)


@router.post("/{asset_id}/listen/finish")
def finish_listening(asset_id: int, _user: User = Depends(get_current_user)):
    global _take
    listener = _listener(asset_id)
    _take = None
    return {"cuts": listener.cuts()}


_Seconds = Annotated[float, Field(ge=0, le=4 * 3600)]


@router.post("/{asset_id}/upload")
def upload_recording(
    asset_id: int,
    video: UploadFile,
    cuts: Annotated[Json[list[tuple[_Seconds, _Seconds]]], Form()] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stream a recording (from the teleprompter, or a video file the user already has) to disk, 500 MB cap.
    It is always named recording.webm; FFmpeg reads the real format from the content.
    `cuts` are the pauses to remove, [[start, end], ...] in seconds. Without it, silences are found from the audio."""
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
        save_cuts(target, None if cuts is None else sorted(cuts))
    except Exception:
        tmp_target.unlink(missing_ok=True)
        raise
    finally:
        video.file.close()
    asset.output_path = str(target)
    asset.approved_at, asset.approved_by = None, ""  # the approval was for the old video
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
