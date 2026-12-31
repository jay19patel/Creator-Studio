"""Cut a long video (a link, or a file on this computer) into Shorts by topic, or into plain parts."""

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.studio_engine.topic_clips import MAX_SHORT_S
from app.tasks import task_cut_shorts_from_youtube
from app.worker import enqueue

router = APIRouter(prefix="/api/shorts", tags=["shorts"])

_VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm", ".mkv")


class ShortCreate(BaseModel):
    youtube_url: str = ""
    file_path: str = ""  # instead of a link
    title: str = ""
    mode: Literal["topics", "duration", "chapters"] = "topics"
    seconds: int = Field(60, ge=15, le=7200)  # wanted length of a Short, or the length of a part
    count: int = Field(1, ge=1, le=10)  # Shorts at most; parts are as many as the video gives


@router.post("")
def create_short(payload: ShortCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    url, file = payload.youtube_url.strip(), payload.file_path.strip()
    if not url and not file:
        raise HTTPException(status_code=400, detail="Give a YouTube URL or choose a video file.")
    if file and (Path(file).suffix.lower() not in _VIDEO_EXTS or not Path(file).is_file()):
        raise HTTPException(status_code=400, detail=f"Choose a video file: {', '.join(_VIDEO_EXTS)}.")
    if payload.mode == "topics" and payload.seconds > MAX_SHORT_S:
        raise HTTPException(status_code=400, detail=f"A Short can be at most {MAX_SHORT_S} seconds long.")
    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip()[:200] or (Path(file).stem[:200] if file else "Shorts from URL"),
        kind="short" if payload.mode == "topics" else "long",
        source_type="youtube_url_clip",
        source_url="" if file else url,
        clip=json.dumps({"mode": payload.mode, "file": file, "seconds": payload.seconds, "count": payload.count, "named": bool(payload.title.strip())}),
        status="queued",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    enqueue(task_cut_shorts_from_youtube, asset.id, heavy=True)
    return {"asset": asset_to_dict(asset)}
