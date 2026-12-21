from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.tasks import task_cut_shorts_from_youtube
from app.worker import enqueue

router = APIRouter(prefix="/api/shorts", tags=["shorts"])


class ShortCreate(BaseModel):
    youtube_url: str
    title: str = ""


@router.post("")
def create_short(payload: ShortCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    url = payload.youtube_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="YouTube URL is required.")
    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip() or "Shorts from URL",
        kind="short",
        source_type="youtube_url_clip",
        source_url=url,
        status="queued",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    enqueue(task_cut_shorts_from_youtube, asset.id, heavy=True)
    return {"asset": asset_to_dict(asset)}
