"""Planner API: describe a series, check its dated videos, start it, and change single videos."""

from __future__ import annotations

import datetime as dt
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents import planner
from app.auth.deps import get_current_user
from app.channels import channel_for
from app.database import get_db
from app.models import ContentPlan, PlanItem, User
from app.worker import enqueue

router = APIRouter(prefix="/api/plans", tags=["planner"])

Format = Literal["ai_video", "facecam", "long_video"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class PlanCreate(BaseModel):
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
    start_date: dt.date
    days: int = Field(7, ge=1, le=62)
    weekdays: set[Annotated[int, Field(ge=0, le=6)]] = Field(default={0, 1, 2, 3, 4, 5, 6}, min_length=1)  # Monday = 0
    times: set[dt.time] = Field(default={dt.time(19)}, min_length=1, max_length=3)  # one video a day for each
    format: Format = "ai_video"
    language: Literal["hinglish", "hi", "gu", "en"] = "hinglish"
    level: Literal["beginner", "intermediate", "advanced"] = "beginner"
    lead_days: int = Field(1, ge=1, le=7)
    long_per_week: int = Field(0, ge=0, le=7)  # the first videos of each week become full 16:9 videos
    repeat: bool = False  # plan the next round by itself when this one ends
    auto_publish: bool = False  # publish without asking, once the copyright check is clear
    channel: str = ""  # YouTube id of the channel to publish on; empty = the first connected one


class PlanUpdate(BaseModel):
    title: Title | None = None
    status: Literal["active", "paused"] | None = None
    repeat: bool | None = None
    auto_publish: bool | None = None


class ItemUpdate(BaseModel):
    title: Title | None = None
    points: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = Field(None, max_length=6)
    format: Format | None = None
    publish_at: AwareDatetime | None = None


def _plan(db: Session, user: User, plan_id: int) -> ContentPlan:
    plan = db.get(ContentPlan, plan_id)
    if plan is None or plan.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Plan not found.")
    return plan


def _item(db: Session, user: User, plan_id: int, item_id: int) -> PlanItem:
    item = db.get(PlanItem, item_id)
    if item is None or item.plan_id != _plan(db, user, plan_id).id:
        raise HTTPException(status_code=404, detail="This video is not in the plan.")
    return item


def _reply(db: Session, plan: ContentPlan) -> dict:
    db.expire_all()
    return {"plan": planner.plan_to_dict(db, plan)}


@router.get("")
def list_plans(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    plans = db.execute(select(ContentPlan).where(ContentPlan.owner_id == user.id).order_by(ContentPlan.id.desc())).scalars().all()
    return {"plans": [planner.plan_to_dict(db, p) for p in plans]}


@router.post("")
def create_plan(payload: PlanCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.channel and channel_for(db, user.id, payload.channel) is None:
        raise HTTPException(status_code=400, detail="That channel is not connected.")
    if payload.repeat and payload.days < 7:
        raise HTTPException(status_code=400, detail="A plan that repeats must be at least 7 days long.")
    settings = payload.model_dump(mode="json", exclude={"description"})
    try:
        plan = planner.create_plan(db, user.id, payload.description, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    enqueue(planner.task_write_plan, plan.id)
    return _reply(db, plan)


@router.get("/{plan_id}")
def get_plan(plan_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _reply(db, _plan(db, user, plan_id))


@router.patch("/{plan_id}")
def update_plan(plan_id: int, payload: PlanUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    plan = _plan(db, user, plan_id)
    if payload.status and plan.status not in ("draft", "active", "paused"):
        raise HTTPException(status_code=400, detail="The plan is not ready yet.")
    plan.title = payload.title or plan.title
    plan.status = payload.status or plan.status
    changed = payload.model_dump(include={"repeat", "auto_publish"}, exclude_none=True)
    settings = json.loads(plan.settings)
    if changed.get("repeat") and settings["days"] < 7:
        raise HTTPException(status_code=400, detail="A plan that repeats must be at least 7 days long.")
    plan.settings = json.dumps({**settings, **changed})
    db.commit()
    if payload.status == "active":
        planner.start_due_items(db, dt.datetime.now(dt.timezone.utc))
    return _reply(db, plan)


@router.post("/{plan_id}/rewrite")
def rewrite_plan(plan_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Ask the AI for all topics again. Only before the plan is started."""
    plan = _plan(db, user, plan_id)
    if plan.status not in ("draft", "failed") or any(i.started_at for i in plan.items):
        raise HTTPException(status_code=400, detail="This plan has already started. Change single videos instead.")
    plan.status, plan.error = "planning", ""
    db.commit()
    enqueue(planner.task_write_plan, plan.id)
    return _reply(db, plan)


@router.delete("/{plan_id}")
def delete_plan(plan_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Videos that were already started stay in the Pipeline."""
    db.delete(_plan(db, user, plan_id))
    db.commit()
    return {"ok": True}


@router.patch("/{plan_id}/items/{item_id}")
def update_item(plan_id: int, item_id: int, payload: ItemUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    item = _item(db, user, plan_id, item_id)
    if item.started_at and (payload.title or payload.points is not None or payload.format):
        raise HTTPException(status_code=400, detail="This video has already started. Open it in the Director to change it.")
    item.title = payload.title or item.title
    item.format = payload.format or item.format
    if payload.points is not None:
        item.points = json.dumps(payload.points)
    if payload.publish_at:
        try:
            planner.reschedule(db, item, payload.publish_at)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return _reply(db, item.plan)


@router.post("/{plan_id}/items/{item_id}/start")
def start_item(plan_id: int, item_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Make this video now instead of waiting for its day. It is still published at its own time."""
    item = _item(db, user, plan_id, item_id)
    planner.start_item(db, item)
    return _reply(db, item.plan)


@router.delete("/{plan_id}/items/{item_id}")
def delete_item(plan_id: int, item_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    item = _item(db, user, plan_id, item_id)
    if item.started_at and item.run_id:
        raise HTTPException(status_code=400, detail="This video has already started. Delete it in the Pipeline.")
    plan = item.plan
    db.delete(item)
    db.commit()
    return _reply(db, plan)
