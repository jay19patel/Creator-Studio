"""Share pack API: export chosen library files and scripts as a .zip, and import someone else's pack (adds only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException

from app import share_pack
from app.auth.deps import get_current_user
from app.database import get_db
from app.db_backup import cleanup_temp_export
from app.models import User

router = APIRouter(prefix="/api/share-pack", tags=["share-pack"])


class ExportRequest(BaseModel):
    asset_ids: list[int] = []
    script_ids: list[int] = []
    include_media: bool = True


class ImportRequest(BaseModel):
    token: str
    assets: list[int] = []
    scripts: list[int] = []


@router.get("")
def export_choices(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Library files and scripts that can go in a pack."""
    return share_pack.export_choices(db, user.id)


@router.post("/export")
def export_pack(payload: ExportRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Download the chosen items as a share pack .zip."""
    if not payload.asset_ids and not payload.script_ids:
        raise HTTPException(status_code=400, detail="Pick at least one item to export.")
    try:
        path, filename = share_pack.export_pack(db, user.id, payload.asset_ids, payload.script_ids, payload.include_media)
    except share_pack.SharePackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(path=path, filename=filename, media_type="application/zip",
                        background=BackgroundTask(cleanup_temp_export, path))


@router.post("/inspect")
def inspect_pack(file: UploadFile = File(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Check an uploaded pack and list what it holds. The returned token imports it within an hour."""
    try:
        return share_pack.inspect_upload(db, user.id, file.file)
    except share_pack.SharePackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        file.file.close()


@router.post("/import")
def import_pack(payload: ImportRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Add the chosen items of an inspected pack. Existing data is never replaced."""
    try:
        return share_pack.import_pack(db, user.id, payload.token, payload.assets, payload.scripts)
    except share_pack.SharePackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/import/{token}")
def discard_pack(token: str, user: User = Depends(get_current_user)):
    """Forget an inspected pack the user decided not to import."""
    share_pack.discard(token)
    return {"ok": True}
