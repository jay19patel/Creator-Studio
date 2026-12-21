from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import BackgroundJob, User
from app.pagination import paginate_items
from app.serializers import job_to_dict

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


_VALID_JOB_FILTERS = frozenset({"all", "running", "succeeded", "failed_or_stub", "failed", "needs_implementation"})


def _filter_jobs_by_status(jobs: list[BackgroundJob], status_filter: str) -> list[BackgroundJob]:
    if status_filter == "all":
        return jobs
    if status_filter == "failed_or_stub":
        return [j for j in jobs if j.status in ("failed", "needs_implementation")]
    return [j for j in jobs if j.status == status_filter]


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
        "running": sum(1 for j in jobs if j.status == "running"),
        "succeeded": sum(1 for j in jobs if j.status == "succeeded"),
        "failed": sum(1 for j in jobs if j.status == "failed"),
        "needs_implementation": sum(1 for j in jobs if j.status == "needs_implementation"),
    }
    filtered = _filter_jobs_by_status(jobs, active_filter)
    jobs_page = paginate_items([job_to_dict(j) for j in filtered], page=page, page_size=page_size)
    return {
        "status_filter": active_filter,
        "jobs": jobs_page["items"],
        "jobs_page": jobs_page,
        "job_counts": job_counts,
    }
