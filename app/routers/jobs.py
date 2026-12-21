from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import BackgroundJob, User
from app.pagination import paginate_items
from app.serializers import job_to_dict

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def jobs_home(
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return paginated background job logs and status counts."""
    jobs = db.execute(select(BackgroundJob).order_by(BackgroundJob.started_at.desc())).scalars().all()
    job_counts = {
        "total": len(jobs),
        "running": sum(1 for j in jobs if j.status == "running"),
        "succeeded": sum(1 for j in jobs if j.status == "succeeded"),
        "failed": sum(1 for j in jobs if j.status == "failed"),
        "needs_implementation": sum(1 for j in jobs if j.status == "needs_implementation"),
    }
    jobs_page = paginate_items([job_to_dict(j) for j in jobs], page=page, page_size=page_size)
    return {"jobs": jobs_page["items"], "jobs_page": jobs_page, "job_counts": job_counts}
