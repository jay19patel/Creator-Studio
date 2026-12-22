"""Pipeline API: start a run, watch its six stages, and give the human approval Publish requires."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.agents.pipeline import (
    _active_job, approve_run, cancel_run, delete_run, pause_run, resume_run, retry_run, run_to_dict, start_run,
)
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import ContentAsset, PipelineRun, User

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


class StartPayload(BaseModel):
    idea_id: int | None = None
    asset_id: int | None = None
    topic: str = ""


def _owned_run(db: Session, user: User, run_id: int) -> PipelineRun:
    run = db.get(PipelineRun, run_id)
    if run is None or run.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Pipeline run not found.")
    return run


def _dict(db: Session, run: PipelineRun) -> dict:
    job = _active_job(db, run) if run.status == "running" else None
    return run_to_dict(run, db.get(ContentAsset, run.asset_id) if run.asset_id else None, job.status if job else "")


@router.get("")
def list_runs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    runs = db.execute(select(PipelineRun).where(PipelineRun.owner_id == user.id).order_by(PipelineRun.id.desc()).limit(50)).scalars().all()
    return {"runs": [_dict(db, r) for r in runs]}


@router.post("")
def create_run(payload: StartPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        run = start_run(db, user.id, idea_id=payload.idea_id, asset_id=payload.asset_id, topic=payload.topic)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run": _dict(db, run)}


@router.get("/{run_id}")
def run_detail(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    return {"run": _dict(db, run), "checkpoint": json.loads(run.checkpoint or "{}")}


@router.post("/{run_id}/approve")
def approve(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    try:
        approve_run(db, run, user.name or user.email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run": _dict(db, run)}


@router.post("/{run_id}/retry")
def retry(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    try:
        retry_run(db, run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run": _dict(db, run)}


def _action(fn, run_id: int, user: User, db: Session) -> dict:
    run = _owned_run(db, user, run_id)
    try:
        fn(db, run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run": _dict(db, run)}


@router.post("/{run_id}/pause")
def pause(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _action(pause_run, run_id, user, db)


@router.post("/{run_id}/resume")
def resume(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _action(resume_run, run_id, user, db)


@router.post("/{run_id}/cancel")
def cancel(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _action(cancel_run, run_id, user, db)


@router.delete("/{run_id}")
def delete(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run = _owned_run(db, user, run_id)
    try:
        delete_run(db, run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}
