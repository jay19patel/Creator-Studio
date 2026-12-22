"""Asset library API: upload, tag, confirm rights, delete. Renders pick from these files."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app import asset_library
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import MediaAsset, User

router = APIRouter(prefix="/api/assets", tags=["assets"])


class AssetUpdate(BaseModel):
    title: str | None = None
    tags: str | None = None
    rights_confirmed: bool | None = None


def _owned(db: Session, user: User, asset_id: int) -> MediaAsset:
    a = db.get(MediaAsset, asset_id)
    if a is None or a.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Asset not found.")
    return a


@router.get("")
def list_assets(kind: str = Query("all"), q: str = Query(""), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(MediaAsset).filter(MediaAsset.owner_id == user.id).order_by(MediaAsset.created_at.desc(), MediaAsset.id.desc()).all()
    counts = {k: sum(1 for a in rows if a.kind == k) for k in asset_library.KINDS}
    if kind != "all":
        rows = [a for a in rows if a.kind == kind]
    if q.strip():
        needle = q.strip().lower()
        rows = [a for a in rows if needle in f"{a.title} {a.tags}".lower()]
    return {
        "assets": [asset_library.asset_to_dict(a) for a in rows],
        "kinds": asset_library.KINDS,
        "extensions": asset_library.EXTENSIONS,
        "counts": {**counts, "all": sum(counts.values())},
        "folder": str(asset_library.library_dir("music").parent),
    }


@router.post("")
def upload_asset(
    file: UploadFile = File(...),
    kind: str = Form(...),
    title: str = Form(""),
    tags: str = Form(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        asset = asset_library.store_upload(db, user.id, kind=kind, filename=file.filename or "", stream=file.file, title=title, tags=tags)
    except asset_library.AssetUploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        file.file.close()
    return {"asset": asset_library.asset_to_dict(asset)}


@router.patch("/{asset_id}")
def update_asset(asset_id: int, payload: AssetUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    a = _owned(db, user, asset_id)
    if payload.title is not None:
        a.title = payload.title.strip()[:255] or a.title
    if payload.tags is not None:
        a.tags = ", ".join(asset_library.tag_list(payload.tags))
    if payload.rights_confirmed is not None:
        a.rights_confirmed = payload.rights_confirmed
    db.commit()
    return {"asset": asset_library.asset_to_dict(a)}


@router.delete("/{asset_id}")
def delete_asset(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Delete the file and its library entry. Videos already rendered keep their copy."""
    a = _owned(db, user, asset_id)
    Path(a.file_path).unlink(missing_ok=True)
    db.delete(a)
    db.commit()
    return {"ok": True}
