from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.database import Base, drop_legacy_columns, engine, ensure_schema_columns
from app.routers.channel import router as channel_router
from app.routers.copyright_check import router as copyright_router
from app.routers.dashboard import router as dashboard_router
from app.routers.files import router as files_router
from app.routers.jobs import router as jobs_router
from app.routers.llm import router as llm_router
from app.routers.record import router as record_router
from app.routers.regenerate import router as regenerate_router
from app.routers.script_video import router as script_video_router
from app.routers.settings import router as settings_router
from app.routers.shorts import router as shorts_router
from app.routers.sources import router as sources_router
from app.routers.system import router as system_router
from app.scheduler import start_scheduler, stop_scheduler
from app.worker import shutdown_worker

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    drop_legacy_columns()
    ensure_schema_columns()
    start_scheduler()
    yield
    stop_scheduler()
    shutdown_worker(wait=False)


app = FastAPI(title="Creator Studio Sidecar", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(dashboard_router)
app.include_router(shorts_router)
app.include_router(regenerate_router)
app.include_router(script_video_router)
app.include_router(sources_router)
app.include_router(record_router)
app.include_router(channel_router)
app.include_router(copyright_router)
app.include_router(jobs_router)
app.include_router(settings_router)
app.include_router(llm_router)
app.include_router(files_router)
app.include_router(system_router)
