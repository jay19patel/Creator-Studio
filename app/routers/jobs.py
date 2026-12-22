import datetime as dt

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app import job_control, tasks
from app.agents import growth, pipeline
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import BackgroundJob, ContentAsset, PipelineRun, User, YouTubeChannel
from app.pagination import paginate_items
from app.serializers import job_to_dict
from app.worker import enqueue, pending_count

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


_VALID_JOB_FILTERS = frozenset({"all", "running", "succeeded", "failed_or_stub", "failed", "needs_implementation"})
_ACTIVE = ("running", "paused")

# task_name -> (function, runs in the heavy render pool, what related_id points at)
_RESTART = {
    "cut_shorts_from_youtube": (tasks.task_cut_shorts_from_youtube, True, "asset"),
    "regenerate_video": (tasks.task_regenerate_video, True, "asset"),
    "render_script_video": (tasks.task_render_script_video, True, "asset"),
    "extract_script_from_video": (tasks.task_extract_script_from_video, False, "asset"),
    "generate_pdf_report": (tasks.task_generate_pdf_report, False, "asset"),
    "process_facecam_recording": (tasks.task_process_facecam_recording, True, "asset"),
    "check_copyright": (tasks.task_check_copyright, False, "other"),
    "sync_youtube_channel": (tasks.task_sync_youtube_channel, False, "other"),
    "refresh_channel_banner": (tasks.task_refresh_channel_banner, False, "other"),
    "advisor_review": (tasks.task_advisor_review, False, "other"),
    "refresh_ideas": (growth.task_refresh_ideas, False, "other"),
}


def _restartable(job: BackgroundJob) -> bool:
    return job.task_name in _RESTART or (job.task_name.startswith("pipeline_") and job.related_kind == "pipeline_run")


def _job_dict(job: BackgroundJob) -> dict:
    if job.status == "running":
        controls = ["pause", "cancel"]
    elif job.status == "paused":
        controls = ["resume", "cancel"]
    else:
        controls = (["restart"] if _restartable(job) and job.related_id else []) + ["delete"]
    return {**job_to_dict(job), "controls": controls}


def _filter_jobs_by_status(jobs: list[BackgroundJob], status_filter: str) -> list[BackgroundJob]:
    if status_filter == "all":
        return jobs
    if status_filter == "running":
        return [j for j in jobs if j.status in _ACTIVE]
    if status_filter == "failed_or_stub":
        return [j for j in jobs if j.status in ("failed", "needs_implementation", "cancelled")]
    return [j for j in jobs if j.status == status_filter]


def _get_job(db: Session, job_id: int) -> BackgroundJob:
    job = db.get(BackgroundJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


def _typical_seconds(db: Session) -> dict[str, float]:
    """Median run time of each task's last 20 successful runs: the basis for "about 2 min left"."""
    rows = db.execute(
        select(BackgroundJob.task_name, BackgroundJob.started_at, BackgroundJob.finished_at)
        .where(BackgroundJob.status == "succeeded", BackgroundJob.finished_at.is_not(None))
        .order_by(BackgroundJob.id.desc()).limit(400)
    ).all()
    by_task: dict[str, list[float]] = {}
    for name, start, end in rows:
        if len(by_task.setdefault(name, [])) < 20 and start and end:
            by_task[name].append((end - start).total_seconds())
    return {name: sorted(v)[len(v) // 2] for name, v in by_task.items() if v}


def _related(db: Session, job: BackgroundJob) -> dict:
    """What the job is working on, and where the UI should go to see it."""
    kind, rid = job.related_kind, job.related_id
    if kind == "content_asset" and rid:
        a = db.get(ContentAsset, rid)
        return {"title": a.title if a else f"Item #{rid}", "view": "script-detail", "id": rid}
    if kind == "pipeline_run" and rid:
        run = db.get(PipelineRun, rid)
        asset = db.get(ContentAsset, run.asset_id) if run and run.asset_id else None
        title = asset.title if asset else (pipeline.run_to_dict(run)["title"] if run else f"Run #{rid}")
        return {"title": title, "view": "script-detail" if asset else "pipeline", "id": asset.id if asset else rid}
    if kind == "youtube_channel" and rid:
        ch = db.get(YouTubeChannel, rid)
        return {"title": ch.channel_title if ch else "YouTube channel", "view": "channel-profile", "id": rid}
    if kind == "advisor":
        return {"title": "Dashboard brief", "view": "dashboard", "id": None}
    return {"title": "", "view": "jobs", "id": None}


@router.get("/active")
def active_jobs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Everything running or paused right now, for the activity dock: progress, current step, time left."""
    now = dt.datetime.now(dt.timezone.utc)
    typical = _typical_seconds(db)
    rows = db.execute(select(BackgroundJob).where(BackgroundJob.status.in_(_ACTIVE)).order_by(BackgroundJob.id.asc())).scalars().all()
    items, seen = [], set()
    for job in rows:
        snap = job_control.snapshot(job.id)
        if snap is not None:
            outer = snap["job_ids"][0]
            if outer in seen:
                continue  # a task running inside a pipeline stage: shown once, under the stage
            seen.add(outer)
        started = job.started_at if job.started_at.tzinfo else job.started_at.replace(tzinfo=dt.timezone.utc)
        elapsed = max(0.0, (now - started).total_seconds())
        progress = snap["progress"] if snap else None
        usual = typical.get(job.task_name)
        if progress and progress >= 8 and elapsed > 3:
            eta = elapsed * (100 - progress) / progress
        elif usual:
            eta = max(0.0, usual - elapsed)
        else:
            eta = None
        items.append({
            **_job_dict(job),
            "progress": round(progress, 1) if progress is not None else None,
            "estimated_progress": round(min(95.0, elapsed / usual * 100), 1) if progress is None and usual else None,
            "step": (snap or {}).get("step") or ("Paused" if job.status == "paused" else "Working…"),
            "elapsed_s": round(elapsed),
            "eta_s": round(eta) if eta is not None else None,
            "usual_s": round(usual) if usual else None,
            "related": _related(db, job),
        })
    return {
        "items": items,
        "running": sum(1 for i in items if i["status"] == "running"),
        "paused": sum(1 for i in items if i["status"] == "paused"),
        "waiting": pending_count(),
    }


@router.get("")
def jobs_home(
    status: str = Query("all"),
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return filtered, paginated background job logs and overall status counts."""
    raw_filter = (status or "all").strip().lower()
    active_filter = raw_filter if raw_filter in _VALID_JOB_FILTERS else "all"

    jobs = db.execute(select(BackgroundJob).order_by(BackgroundJob.started_at.desc())).scalars().all()
    job_counts = {
        "total": len(jobs),
        "running": sum(1 for j in jobs if j.status in _ACTIVE),
        "paused": sum(1 for j in jobs if j.status == "paused"),
        "succeeded": sum(1 for j in jobs if j.status == "succeeded"),
        "failed": sum(1 for j in jobs if j.status == "failed"),
        "cancelled": sum(1 for j in jobs if j.status == "cancelled"),
        "needs_implementation": sum(1 for j in jobs if j.status == "needs_implementation"),
    }
    filtered = _filter_jobs_by_status(jobs, active_filter)
    jobs_page = paginate_items([_job_dict(j) for j in filtered], page=page, page_size=page_size)
    return {
        "status_filter": active_filter,
        "jobs": jobs_page["items"],
        "jobs_page": jobs_page,
        "job_counts": job_counts,
    }


def _control(db: Session, job: BackgroundJob, action: str, new_status: str, allowed: tuple[str, ...]) -> dict:
    if job.status not in allowed:
        raise HTTPException(status_code=409, detail=f"A {job.status.replace('_', ' ')} job can't be {action}d.")
    if not getattr(job_control, action)(job.id):
        # The row says it's active but nothing is running it (left over from a crash): close it out.
        job.status, job.finished_at = "cancelled" if action == "cancel" else "failed", dt.datetime.now(dt.timezone.utc)
        db.commit()
        raise HTTPException(status_code=409, detail="That job had already stopped. Its status was updated.")
    job.status = new_status
    db.commit()
    return {"ok": True, "job": _job_dict(job)}


@router.post("/{job_id}/pause")
def pause_job(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Freeze the running render/download now; AI requests already in flight finish first."""
    return _control(db, _get_job(db, job_id), "pause", "paused", ("running",))


@router.post("/{job_id}/resume")
def resume_job(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _control(db, _get_job(db, job_id), "resume", "running", ("paused",))


@router.post("/{job_id}/cancel")
def cancel_job(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _control(db, _get_job(db, job_id), "cancel", "cancelled", _ACTIVE)


@router.post("/{job_id}/restart")
def restart_job(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Queue the same task again for the same item."""
    job = _get_job(db, job_id)
    if job.status in _ACTIVE:
        raise HTTPException(status_code=409, detail="This job is still running. Cancel it first to restart it.")
    if not _restartable(job) or not job.related_id:
        raise HTTPException(status_code=409, detail="This kind of job can't be restarted.")
    same = db.query(BackgroundJob).filter(
        BackgroundJob.task_name == job.task_name, BackgroundJob.related_id == job.related_id, BackgroundJob.status.in_(_ACTIVE)
    ).first()
    if same is not None:
        raise HTTPException(status_code=409, detail="The same job is already running.")

    if job.task_name.startswith("pipeline_"):
        run = db.get(PipelineRun, job.related_id)
        if run is None:
            raise HTTPException(status_code=404, detail="That pipeline run no longer exists.")
        if run.status in ("failed", "blocked"):
            pipeline.retry_run(db, run)
        elif run.status in ("ready", "waiting", "paused"):
            raise HTTPException(status_code=409, detail="That pipeline run is not stuck; it continues on its own.")
        else:
            raise HTTPException(status_code=409, detail=f"That pipeline run is {run.status.replace('_', ' ')}; nothing to restart.")
        return {"ok": True}

    fn, heavy, target = _RESTART[job.task_name]
    if target == "asset":
        asset = db.get(ContentAsset, job.related_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="That item was deleted, so its job can't be restarted.")
        asset.status, asset.error = "queued", ""
        db.commit()
    enqueue(fn, job.related_id, heavy=heavy)
    return {"ok": True}


@router.delete("/{job_id}")
def delete_job(job_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Remove a finished job from the history. Running or paused jobs must be cancelled first."""
    job = _get_job(db, job_id)
    if job.status in _ACTIVE:
        raise HTTPException(status_code=409, detail="Cancel the job before deleting it.")
    db.delete(job)
    db.commit()
    return {"ok": True}


@router.delete("")
def clear_finished_jobs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Clear the whole history of finished jobs (running and paused ones stay)."""
    deleted = db.query(BackgroundJob).filter(BackgroundJob.status.notin_(_ACTIVE)).delete(synchronize_session=False)
    db.commit()
    return {"ok": True, "deleted": deleted}
