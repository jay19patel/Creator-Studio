"""Pipeline API: start a run, watch its six stages, and give the human approval Publish requires."""

from __future__ import annotations

import json
from typing import Literal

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
from app.models import ContentAsset, PipelineRun, PipelineStage, User
from app.serializers import asset_to_dict

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


class StartPayload(BaseModel):
    idea_id: int | None = None
    asset_id: int | None = None
    topic: str = ""
    format: Literal["", "ai_video", "facecam"] = ""
    language: Literal["", "hinglish", "hi", "gu", "en"] = ""  # of the script; "" follows the topic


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


# A video made by hand (no pipeline run) still sits on the same six stages.
_MANUAL_STAGE = {"draft": ("script", "draft"), "processing": ("production", "running"), "copyright_check": ("review", "needs_review"),
                 "ready_to_upload": ("publish", "ready_to_upload"), "scheduled": ("publish", "scheduled"), "uploaded": ("learn", "published")}
_NEEDS_YOU = {"awaiting_choice", "awaiting_approval", "blocked", "failed", "needs_review", "ready_to_upload"}


@router.get("/items")
def pipeline_items(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Every video made from a script, in one list on the six pipeline stages. Old videos cut from a link are only in the Content library."""
    assets = db.execute(select(ContentAsset).where(ContentAsset.owner_id == user.id,
                                                   ContentAsset.source_type.not_like("youtube_url%"))).scalars().all()
    runs = db.execute(select(PipelineRun).where(PipelineRun.owner_id == user.id).order_by(PipelineRun.id.desc())).scalars().all()
    latest: dict[int, PipelineRun] = {}
    for run in runs:
        if run.asset_id and run.asset_id not in latest:
            latest[run.asset_id] = run
    items = []
    for asset in assets:
        a = asset_to_dict(asset)
        run = latest.get(asset.id)
        if run is not None:
            r = _dict(db, run)
            stage, status, hold, error = r["stage"], ("paused" if r["job_status"] == "paused" else r["status"]), r["hold"], r["error"]
        else:
            stage, status = _MANUAL_STAGE.get(a["pipeline_stage"], ("script", "draft"))
            if asset.status in ("failed", "needs_implementation"):
                status = "failed"
            hold, error = "", asset.error
        items.append({
            "key": f"asset-{asset.id}", "asset_id": asset.id, "run_id": run.id if run else None, "mode": "auto" if run else "manual",
            "title": asset.title, "kind": asset.kind, "source_type": asset.source_type, "stage": stage, "status": status,
            "needs_you": status in _NEEDS_YOU, "hold": hold, "error": error, "thumbnail_path": a["thumbnail_path"], "output_path": a["output_path"],
            "lesson": run.lesson if run else "", "performance": run.performance if run else "",
            "updated_at": max(filter(None, [a["updated_at"], run.updated_at.isoformat() if run and run.updated_at else None])),
        })
    for run in runs:
        if run.asset_id is None and run.stage in (PipelineStage.research, PipelineStage.script):  # no video item yet; later stages mean it was deleted
            r = _dict(db, run)
            items.append({
                "key": f"run-{run.id}", "asset_id": None, "run_id": run.id, "mode": "auto", "title": r["title"], "kind": "short",
                "source_type": "script", "stage": r["stage"], "status": r["status"], "needs_you": r["status"] in _NEEDS_YOU,
                "hold": r["hold"], "error": r["error"], "thumbnail_path": "", "lesson": "", "performance": "", "updated_at": r["updated_at"],
            })
    items.sort(key=lambda i: i["updated_at"] or "", reverse=True)
    counts = {
        "all": len(items),
        "needs_you": sum(i["needs_you"] for i in items),
        "drafts": sum(i["status"] == "draft" for i in items),
        "in_progress": sum(i["status"] in ("ready", "running", "waiting", "paused") and i["stage"] not in ("learn", "done") for i in items),
        "published": sum(i["stage"] in ("learn", "done") for i in items),
    }
    return {"items": items, "counts": counts}


@router.post("")
def create_run(payload: StartPayload, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        run = start_run(db, user.id, idea_id=payload.idea_id, asset_id=payload.asset_id, topic=payload.topic, fmt=payload.format, language=payload.language)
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
