"""Logs every background task run to the BackgroundJob table so /jobs has
something to show. See app/models.py::BackgroundJob.
"""

from __future__ import annotations

import datetime as dt
from contextlib import contextmanager

from app.job_control import JobCancelled, attach, detach
from app.models import BackgroundJob


@contextmanager
def track_job(db, *, task_name: str, related_kind: str = "", related_id: int | None = None):
    """Wrap a task body with this. Set `job.status` inside the block (e.g. to
    "needs_implementation") to record a specific outcome; leave it alone and a
    clean exit is logged as "succeeded". A raised exception is always logged
    as "failed" and re-raised.
    """
    job = BackgroundJob(
        task_name=task_name,
        related_kind=related_kind,
        related_id=related_id,
        status="running",
        started_at=dt.datetime.now(dt.timezone.utc),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    ctl, token = attach(job.id)
    try:
        yield job
    except Exception as exc:
        db.rollback()
        refreshed_job = db.get(BackgroundJob, job.id)
        if refreshed_job is not None:
            job = refreshed_job
        if isinstance(exc, JobCancelled) or ctl.cancelled.is_set():
            job.status, job.error = "cancelled", ""
        else:
            job.status = "failed"
            job.error = str(exc)[:2000]
        raise
    else:
        db.refresh(job)  # the user may have paused/cancelled it from the Jobs page meanwhile
        if job.status in ("running", "paused"):
            job.status = "succeeded"
    finally:
        detach(job.id, token)
        job.finished_at = dt.datetime.now(dt.timezone.utc)
        db.add(job)
        db.commit()


def mark_stale_running_jobs_failed(db) -> int:
    """Mark any leftover 'running'/'paused' jobs from a crashed or killed session as failed."""
    rows = db.query(BackgroundJob).filter(BackgroundJob.status.in_(("running", "paused"))).all()
    if not rows:
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    for job in rows:
        job.status = "failed"
        job.error = "Interrupted because Creator Studio closed or restarted."
        job.finished_at = now
    db.commit()
    return len(rows)
