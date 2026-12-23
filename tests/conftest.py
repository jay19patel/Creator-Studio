"""Shared test setup: isolated settings dir + DB session + owner for the agent / job tests."""

import os
from types import SimpleNamespace

os.environ.setdefault("ENCRYPTION_KEY", "zL1uG8m8fQe2m9b8G8r1b6Y3hT0y2kqk3f9o4F3w7bQ=")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_creator_studio.db")

import pytest  # noqa: E402

import app.config as cfg  # noqa: E402
from app.auth.deps import get_or_create_desktop_user  # noqa: E402
from app.database import Base, SessionLocal, engine, ensure_schema_columns  # noqa: E402
from app.models import BackgroundJob, ContentAsset, MediaAsset, PipelineRun, YouTubeChannel  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Isolated settings dir + DB session + owner; rows created through `env.track` are removed afterwards."""
    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    cfg.update_user_settings({"workspace_dir": str(tmp_path / "ws")})  # never the real ~/Documents folder
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    db = SessionLocal()
    user = get_or_create_desktop_user(db)
    db.query(BackgroundJob).filter(BackgroundJob.status.in_(("running", "paused"))).delete(synchronize_session=False)
    db.query(MediaAsset).filter(MediaAsset.owner_id == user.id).delete(synchronize_session=False)
    db.commit()
    created: list = []
    job_ids: list[int] = []

    def make_channel(**kw):
        ch = YouTubeChannel(owner_id=user.id, channel_id=f"UC_T{len(created)}_{os.urandom(3).hex()}",
                            channel_title="Test", refresh_token_enc="tok", **kw)
        db.add(ch)
        db.commit()
        created.append(ch)
        return ch

    yield SimpleNamespace(db=db, user=user, tmp=tmp_path, make_channel=make_channel, track=created.append, jobs=job_ids)
    db.rollback()
    db.query(PipelineRun).filter(PipelineRun.owner_id == user.id).delete()
    db.query(MediaAsset).filter(MediaAsset.owner_id == user.id).delete(synchronize_session=False)
    db.query(ContentAsset).filter(ContentAsset.title.like("T-%")).delete(synchronize_session=False)
    db.query(BackgroundJob).filter(BackgroundJob.task_name.like("t_%")).delete(synchronize_session=False)
    if job_ids:
        db.query(BackgroundJob).filter(BackgroundJob.id.in_(job_ids)).delete(synchronize_session=False)
    for obj in created:
        row = db.get(type(obj), obj.id)
        if row is not None:
            db.delete(row)
    db.commit()
    db.close()


