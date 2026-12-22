"""Content library actions: bulk delete and retry."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.asset_ops import AssetBusy, delete_asset, rerun_asset
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User

router = APIRouter(prefix="/api/library", tags=["library"])


class DeleteItems(BaseModel):
    ids: list[int]
    delete_files: bool = False


def _owned(db: Session, user: User, asset_id: int) -> ContentAsset:
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Item not found.")
    return asset


@router.post("/delete")
def delete_items(payload: DeleteItems, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Delete library items (not from YouTube). Items being made or used by a pipeline run are skipped, with the reason."""
    results, freed = [], 0
    for asset_id in payload.ids:
        asset = db.get(ContentAsset, asset_id)
        if asset is None or asset.owner_id != user.id:
            results.append({"id": asset_id, "ok": False, "error": "Item not found."})
            continue
        try:
            freed += delete_asset(db, asset, delete_files=payload.delete_files)
            results.append({"id": asset_id, "ok": True})
        except AssetBusy as exc:
            results.append({"id": asset_id, "ok": False, "title": asset.title, "error": str(exc)})
    return {"results": results, "deleted": sum(r["ok"] for r in results), "freed_bytes": freed}


@router.post("/{asset_id}/retry")
def retry_item(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = _owned(db, user, asset_id)
    try:
        task = rerun_asset(db, asset)
    except AssetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "task": task}
