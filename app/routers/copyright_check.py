from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.pagination import paginate_items
from app.serializers import asset_to_dict
from app.tasks import task_check_copyright
from app.worker import enqueue

router = APIRouter(prefix="/api/copyright", tags=["copyright"])


@router.get("")
def copyright_home(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return paginated content assets and copyright check counts."""
    assets = (
        db.execute(select(ContentAsset).where(ContentAsset.owner_id == user.id).order_by(ContentAsset.id.desc()))
        .scalars()
        .all()
    )
    check_counts = {
        "total": len(assets),
        "clear": sum(1 for a in assets if a.copyright_check and a.copyright_check.status == "clear"),
        "flagged": sum(1 for a in assets if a.copyright_check and a.copyright_check.status == "flagged"),
        "unchecked": sum(1 for a in assets if not a.copyright_check),
    }
    assets_page = paginate_items([asset_to_dict(a) for a in assets], page=page, page_size=page_size)
    return {"assets": assets_page["items"], "assets_page": assets_page, "check_counts": check_counts}


@router.post("/{asset_id}/check")
def run_check(asset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    asset = db.get(ContentAsset, asset_id)
    if asset is None or asset.owner_id != user.id:
        raise HTTPException(status_code=404)
    enqueue(task_check_copyright, asset.id)
    return {"ok": True}
