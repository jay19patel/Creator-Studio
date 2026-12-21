from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, NewsIdea, User, YouTubeChannel
from app.pagination import paginate_items
from app.routers.channel import _tag_breakdown
from app.serializers import asset_to_dict, idea_to_dict
from app.tasks import task_render_script_video, task_research_daily_news
from app.worker import enqueue

router = APIRouter(prefix="/api/sources", tags=["sources"])


class IdeaCreate(BaseModel):
    title: str
    summary: str = ""
    source_url: str = ""
    category: str = "tech"
    source_kind: str = "own_idea"


def _owned_idea(db: Session, user: User, idea_id: int) -> NewsIdea:
    idea = db.get(NewsIdea, idea_id)
    if idea is None or idea.owner_id != user.id:
        raise HTTPException(status_code=404)
    return idea


@router.get("")
def sources_home(
    source_filter: str = Query("all", alias="filter"),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return filtered, paginated content ideas and top-performing tags."""
    ideas = (
        db.execute(select(NewsIdea).where(NewsIdea.owner_id == user.id).order_by(NewsIdea.created_at.desc()))
        .scalars()
        .all()
    )
    active_filter = source_filter.strip().lower()
    if active_filter == "news":
        filtered_ideas = [i for i in ideas if i.source_kind == "news"]
    elif active_filter in ("new", "used"):
        filtered_ideas = [i for i in ideas if i.status == active_filter]
    else:
        filtered_ideas = ideas
    ideas_page = paginate_items([idea_to_dict(i) for i in filtered_ideas], page=page, page_size=page_size)

    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    top_tags = []
    for c in channels:
        top_tags.extend(_tag_breakdown(c.videos))
    top_tags.sort(key=lambda r: r["avg_views"], reverse=True)
    source_counts = {
        "total": len(ideas),
        "new": sum(1 for i in ideas if i.status == "new"),
        "used": sum(1 for i in ideas if i.status == "used"),
        "news": sum(1 for i in ideas if i.source_kind == "news"),
    }
    return {
        "ideas": ideas_page["items"],
        "ideas_page": ideas_page,
        "top_tags": top_tags[:3],
        "source_counts": source_counts,
    }


@router.post("/research")
def run_research(user: User = Depends(get_current_user)):
    enqueue(task_research_daily_news, user.id)
    return {"ok": True}


@router.post("")
def add_idea(payload: IdeaCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title is required.")
    idea = NewsIdea(
        owner_id=user.id,
        title=title,
        summary=payload.summary.strip(),
        source_url=payload.source_url.strip(),
        category=payload.category,
        source_kind=payload.source_kind,
    )
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return {"idea": idea_to_dict(idea)}


@router.post("/{idea_id}/ai-video")
def create_ai_video_from_idea(idea_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    idea = _owned_idea(db, user, idea_id)
    asset = ContentAsset(
        owner_id=user.id,
        title=idea.title,
        kind="short",
        source_type="news_short",
        source_url=idea.source_url,
        script_text=idea.summary or idea.title,
        style="news_breakdown",
        status="queued",
    )
    db.add(asset)
    idea.status = "used"
    db.commit()
    db.refresh(asset)
    enqueue(task_render_script_video, asset.id)
    return {"asset": asset_to_dict(asset)}


@router.post("/{idea_id}/facecam")
def create_facecam_from_idea(idea_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    idea = _owned_idea(db, user, idea_id)
    asset = ContentAsset(
        owner_id=user.id,
        title=idea.title,
        kind="short",
        source_type="facecam_recording",
        script_text=idea.summary or idea.title,
        status="draft",
    )
    db.add(asset)
    idea.status = "used"
    db.commit()
    db.refresh(asset)
    return {"asset": asset_to_dict(asset)}
