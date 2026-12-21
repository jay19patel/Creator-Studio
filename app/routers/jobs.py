from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.database import get_db
from app.models import BackgroundJob, User
from app.serializers import job_to_dict

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def jobs_home(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    jobs = db.execute(select(BackgroundJob).order_by(BackgroundJob.started_at.desc()).limit(100)).scalars().all()
    job_counts = {
        "total": len(jobs),
        "running": sum(1 for j in jobs if j.status == "running"),
        "succeeded": sum(1 for j in jobs if j.status == "succeeded"),
        "failed": sum(1 for j in jobs if j.status == "failed"),
        "needs_implementation": sum(1 for j in jobs if j.status == "needs_implementation"),
    }
    return {"jobs": [job_to_dict(j) for j in jobs], "job_counts": job_counts}
