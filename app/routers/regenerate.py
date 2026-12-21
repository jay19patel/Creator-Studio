from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, User
from app.serializers import asset_to_dict
from app.tasks import task_regenerate_video
from app.worker import enqueue

router = APIRouter(prefix="/api/regenerate", tags=["regenerate"])


class RegenerateCreate(BaseModel):
    source_url: str
    title: str = ""


@router.post("")
def create_regenerate(payload: RegenerateCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    url = payload.source_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Source URL is required.")
    asset = ContentAsset(
        owner_id=user.id,
        title=payload.title.strip() or "Regenerated video",
        kind="long",
        source_type="youtube_url_regenerate",
        source_url=url,
        status="queued",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    enqueue(task_regenerate_video, asset.id, heavy=True)
    return {"asset": asset_to_dict(asset)}
