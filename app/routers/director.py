"""Look, voice and music of one video (the optional edit page): read a script, choose AI video or facecam, change the defaults, make the video."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents.pipeline import make_video
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.routers.script_video import _script_item_dict
from app.studio_engine import director

router = APIRouter(prefix="/api/director", tags=["director"])


class ChoosePayload(BaseModel):
    format: str


class DefaultsPayload(BaseModel):
    look: str | None = None
    style: str | None = None
    music_id: int | None = None


def _owned(db: Session, user: User, asset_id: int, *, change: bool = False) -> ContentAsset:
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id or asset.kind != "short":
        raise HTTPException(status_code=404, detail="Script not found, or it is not a Short.")
    if change and asset.status in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="This video is being made right now. Wait for it to finish.")
    if change and asset.youtube_video_id:
        raise HTTPException(status_code=409, detail="This video is already on YouTube. Start a new one instead.")
    return asset


def _reply(db: Session, asset: ContentAsset) -> dict:
    return {"script": _script_item_dict(asset), "brief": director.brief(db, asset)}


def _do(db: Session, asset: ContentAsset, action) -> dict:
    try:
        action()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.refresh(asset)
    return _reply(db, asset)


@router.get("/{asset_id}")
def get_brief(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _reply(db, _owned(db, user, asset_id))


@router.post("/{asset_id}/prepare")
def prepare(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned(db, user, asset_id, change=True)
    return _do(db, asset, lambda: director.prepare(db, asset))


@router.post("/{asset_id}/choose")
def choose(asset_id: int, payload: ChoosePayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned(db, user, asset_id, change=True)
    return _do(db, asset, lambda: director.choose(db, asset, payload.format))


@router.patch("/{asset_id}")
def change_defaults(asset_id: int, payload: DefaultsPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned(db, user, asset_id, change=True)
    return _do(db, asset, lambda: director.update(db, asset, **payload.model_dump()))


@router.post("/{asset_id}/make")
def make(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """AI video only: facecam starts from the uploaded recording (see record.py)."""
    asset = _owned(db, user, asset_id, change=True)
    if director.info(asset).get("format") != "ai_video":
        raise HTTPException(status_code=400, detail="Choose AI video first. For facecam, record or upload your video.")
    return _do(db, asset, lambda: make_video(db, asset))
