import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.auth.deps import verify_sidecar_token
from app.config import get_settings
from app.database import Base, SessionLocal, drop_legacy_columns, engine, ensure_schema_columns
from app.agents.pipeline import resume_interrupted_runs
from app.job_control import kill_children
from app.jobs import mark_stale_running_jobs_failed, reset_interrupted_assets
from app.routers.assets import router as assets_router
from app.routers.calendar import router as calendar_router
from app.routers.channel import router as channel_router
from app.routers.channel_profile import router as channel_profile_router
from app.routers.dashboard import router as dashboard_router
from app.routers.files import router as files_router
from app.routers.jobs import router as jobs_router
from app.routers.library import router as library_router
from app.routers.llm import router as llm_router
from app.routers.pipeline import router as pipeline_router
from app.routers.director import router as director_router
from app.routers.planner import router as planner_router
from app.routers.record import router as record_router
from app.routers.regenerate import router as regenerate_router
from app.routers.script_video import router as script_video_router
from app.routers.settings import router as settings_router
from app.routers.share_pack import router as share_pack_router
from app.routers.shorts import router as shorts_router
from app.routers.strategy import router as strategy_router
from app.routers.system import router as system_router
from app.routers.trends import router as trends_router
from app.routers.voices import router as voices_router
from app.scheduler import start_scheduler, stop_scheduler
from app.worker import shutdown_worker

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    drop_legacy_columns()
    ensure_schema_columns()
    db = SessionLocal()
    try:
        mark_stale_running_jobs_failed(db)
        reset_interrupted_assets(db)
        resume_interrupted_runs(db)
    finally:
        db.close()
    start_scheduler()
    yield
    stop_scheduler()
    shutdown_worker(wait=False)
    if os.environ.get("CREATOR_STUDIO_PARENT_PID"):
        # Started by Electron: leave now. Python would wait for running renders first, and letting them fail would
        # mark them failed, while the next start picks up work that was simply cut off.
        kill_children()
        os._exit(0)


app = FastAPI(
    title="Creator Studio Sidecar",
    lifespan=lifespan,
    dependencies=[Depends(verify_sidecar_token)],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(dashboard_router)
app.include_router(shorts_router)
app.include_router(regenerate_router)
app.include_router(script_video_router)
app.include_router(record_router)
app.include_router(director_router)
app.include_router(calendar_router)
app.include_router(channel_router)
app.include_router(channel_profile_router)
app.include_router(trends_router)
app.include_router(strategy_router)
app.include_router(pipeline_router)
app.include_router(planner_router)
app.include_router(jobs_router)
app.include_router(settings_router)
app.include_router(share_pack_router)
app.include_router(llm_router)
app.include_router(files_router)
app.include_router(library_router)
app.include_router(assets_router)
app.include_router(voices_router)
app.include_router(system_router)
