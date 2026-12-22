import datetime as dt

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app import job_control, tasks
from app.agents import growth, pipeline
from app.auth.deps import get_current_user
from app.database import get_db
from app.models import BackgroundJob, ContentAsset, PipelineRun, User
from app.pagination import paginate_items
from app.serializers import job_to_dict
from app.worker import enqueue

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
