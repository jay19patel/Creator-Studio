"""Tests covering security hardening, SQLite reliability, retries, and upload streaming."""

from __future__ import annotations

import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError

from app.auth.google_oauth import _oauth_done_html
from app.config import _write_json_settings
from app.db_backup import DatabaseBusyError, import_sqlite_database, _ro_sqlite_uri
from app.jobs import mark_stale_running_jobs_failed
from app.main import app
from app.models import BackgroundJob, ContentAsset
from app.youtube.service import _execute_with_retry


client = TestClient(app)


def test_sidecar_bearer_token_enforcement(monkeypatch):
    monkeypatch.setenv("CREATOR_STUDIO_SIDECAR_TOKEN", "super-secret-launch-token")
    assert client.get("/health").status_code == 200
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/settings", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/settings", headers={"Authorization": "Bearer super-secret-launch-token"}).status_code == 200


def test_oauth_done_html_escapes_script_injection():
    resp = _oauth_done_html("Done <script>alert(1)</script>", 'Hi "<img src=x onerror=alert(1)>"')
    body = resp.body.decode("utf-8")
    assert "<script>" not in body
    assert "<img " not in body
    assert "&lt;script&gt;" in body


def test_settings_json_written_with_owner_only_permissions(tmp_path: Path):
    target = tmp_path / "settings.json"
    _write_json_settings(target, {"secret_key": "abc"})
    mode = stat.S_IMODE(target.stat().st_mode)
    assert mode == 0o600


def test_ro_sqlite_uri_encodes_special_chars(tmp_path: Path):
    special = tmp_path / "my #db 100%.sqlite"
    uri = _ro_sqlite_uri(special)
    assert "%20" in uri and "%23" in uri and "%25" in uri


def test_mark_stale_running_jobs_failed():
    from app.database import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    job_id = None
    try:
        job = BackgroundJob(task_name="stuck_test_job", status="running")
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id = job.id

        count = mark_stale_running_jobs_failed(db)
        assert count >= 1
        db.expire_all()
        updated = db.get(BackgroundJob, job_id)
        assert updated is not None
        assert updated.status == "failed"
        assert updated.finished_at is not None
    finally:
        if job_id is not None:
            row = db.get(BackgroundJob, job_id)
            if row is not None:
                db.delete(row)
                db.commit()
        db.close()


def test_import_sqlite_database_rejects_when_job_running(tmp_path: Path, monkeypatch):
    import sqlite3

    import app.config as cfg
    import app.database as database
    import app.db_backup as db_backup
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    live = tmp_path / "live.db"
    backup = tmp_path / "upload.db"
    eng = create_engine(f"sqlite:///{live}", connect_args={"check_same_thread": False})
    sess_cls = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{live}")
    monkeypatch.setattr(database, "engine", eng)
    monkeypatch.setattr(database, "SessionLocal", sess_cls)
    monkeypatch.setattr(db_backup, "engine", eng)
    monkeypatch.setattr(db_backup, "SessionLocal", sess_cls)
    database.Base.metadata.create_all(bind=eng)

    # Create valid upload copy
    src = sqlite3.connect(str(live))
    dst = sqlite3.connect(str(backup))
    src.backup(dst)
    dst.close()
    src.close()

    # Seed one actively running job
    s = sess_cls()
    s.add(BackgroundJob(task_name="render_script_video", status="running"))
    s.commit()
    s.close()

    with pytest.raises(DatabaseBusyError, match="running background job"):
        import_sqlite_database(backup)
    eng.dispose()


def test_upload_recording_streams_and_rejects_oversized(tmp_path: Path, monkeypatch):
    import app.routers.record as rec_mod
    from app.auth.deps import get_or_create_desktop_user
    from app.config import get_settings
    from app.database import Base, SessionLocal, engine

    monkeypatch.setattr(get_settings(), "workspace_dir", str(tmp_path))
    monkeypatch.setattr(rec_mod, "MAX_RECORDING_BYTES", 1024)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    asset_id = None
    try:
        user = get_or_create_desktop_user(db)
        asset = ContentAsset(
            owner_id=user.id,
            title="Stream Upload Test",
            kind="short",
            source_type="facecam_recording",
            script_text="Testing streaming upload.",
            status="draft",
        )
        db.add(asset)
        db.commit()
        asset_id = asset.id

        too_big = client.post(
            f"/api/record/{asset_id}/upload",
            files={"video": ("rec.webm", b"x" * 2048, "video/webm")},
        )
        assert too_big.status_code == 413
    finally:
        if asset_id is not None:
            row = db.get(ContentAsset, asset_id)
            if row is not None:
                db.delete(row)
                db.commit()
        db.close()


def test_upload_banner_rejects_fake_image_bytes(monkeypatch):
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine
    from app.models import YouTubeChannel

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(owner_id=user.id, channel_id="UC_FAKE_IMG", channel_title="Fake Img Test")
        db.add(ch)
        db.commit()
        ch_id = ch.id

        resp = client.post(
            f"/api/channel-profile/{ch_id}/banner",
            files={"file": ("evil.png", b"not actually a png", "image/png")},
        )
        assert resp.status_code == 400
        assert "not a valid image" in resp.json()["detail"].lower()
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
                db.commit()
        db.close()


def test_execute_with_retry_recovers_from_429(monkeypatch):
    monkeypatch.setattr("app.youtube.service.time.sleep", lambda _s: None)
    calls = {"n": 0}

    class _FakeReq:
        def execute(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise HttpError(SimpleNamespace(status=429, reason="Rate Limit"), b'{"error":{"message":"quota"}}')
            return {"ok": True}

    assert _execute_with_retry(_FakeReq(), attempts=3) == {"ok": True}
    assert calls["n"] == 2


def test_sidecar_stops_itself_when_the_electron_parent_dies():
    """A crashed / force-killed Electron must not leave the sidecar holding port 8084."""
    import subprocess
    import sys
    import time
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    parent = subprocess.Popen(["sleep", "30"])
    child = subprocess.Popen(
        [sys.executable, "-c", f"import time, app.sidecar as s; s.exit_with_parent({parent.pid}, 0.2); time.sleep(30)"],
        cwd=repo, start_new_session=True,  # Electron starts the sidecar as its own process group too
    )
    try:
        time.sleep(1.0)
        assert child.poll() is None  # parent alive: keep running
        parent.kill()
        parent.wait()
        assert child.wait(timeout=5) is not None  # parent gone: the watchdog stopped it
    finally:
        for p in (parent, child):
            if p.poll() is None:
                p.kill()


def test_parent_watch_is_off_without_a_parent_pid():
    from app.sidecar import exit_with_parent

    assert exit_with_parent(0) is None and exit_with_parent(1) is None


def test_videos_left_processing_by_a_closed_app_are_unlocked(env):
    from app.jobs import reset_interrupted_assets
    from app.models import ContentAsset

    made = env.tmp / "made.mp4"
    made.write_bytes(b"v")
    old = ContentAsset(owner_id=env.user.id, title="T-stuck-a", kind="short", source_type="script", status="processing", output_path=str(made))
    new = ContentAsset(owner_id=env.user.id, title="T-stuck-b", kind="short", source_type="script", status="queued")
    env.db.add_all([old, new])
    env.db.commit()
    assert reset_interrupted_assets(env.db) >= 2
    env.db.expire_all()
    assert (old.status, new.status) == ("done", "draft") and "closed" in new.error
