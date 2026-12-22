from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.asset_ops import AssetBusy, busy_reason, forget_files_in
from app.auth.deps import get_current_user
from app.database import get_db
from app.media_store import WorkspaceDeleteError, delete_item_folder, is_inside, item_folder, list_workspace
from app.models import ContentAsset, User

router = APIRouter(prefix="/api/files", tags=["files"])


class DeleteFiles(BaseModel):
    paths: list[str]


@router.get("")
def workspace_files(user: User = Depends(get_current_user)):
    return list_workspace()


@router.post("/delete")
def delete_files(payload: DeleteFiles, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Permanently delete item folders from the workspace. Library entries that pointed into a deleted
    folder keep their script but lose the video path. Anything still being made is skipped."""
    results, freed_total = [], 0
    for path in payload.paths:
        try:
            folder = item_folder(path)
            for asset in db.query(ContentAsset).filter(ContentAsset.owner_id == user.id):
                if (is_inside(asset.output_path, folder) or is_inside(asset.thumbnail_path, folder)) and (reason := busy_reason(db, asset)):
                    raise AssetBusy(reason)
            freed = delete_item_folder(folder)
            forget_files_in(db, folder)
            freed_total += freed
            results.append({"path": path, "ok": True, "freed_bytes": freed})
        except (WorkspaceDeleteError, AssetBusy, FileNotFoundError, OSError) as exc:
            results.append({"path": path, "ok": False, "error": str(exc)})
    return {"results": results, "deleted": sum(r["ok"] for r in results), "freed_bytes": freed_total}
