"""Tests for the Creator Studio Python desktop sidecar."""

import os

os.environ.setdefault("ENCRYPTION_KEY", "zL1uG8m8fQe2m9b8G8r1b6Y3hT0y2kqk3f9o4F3w7bQ=")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_creator_studio.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.auth.crypto import decrypt, encrypt  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def test_health_endpoint():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_bootstrap_and_dashboard_desktop_mode():
    from app.database import Base, engine, ensure_schema_columns

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    resp = client.get("/api/bootstrap")
    assert resp.status_code == 200
    data = resp.json()
    assert "user" in data
    assert "styles" in data

    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    assert "assets" in dash.json()
    assert "asset_counts" in dash.json()


def test_settings_api_persists_without_exposing_secrets(tmp_path, monkeypatch):
    import app.config as cfg

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))

    res = client.post(
        "/api/settings",
        json={
            "google_client_id": "cid-123",
            "google_client_secret": "secret-xyz",
            "llm_model": "ollama/qwen2.5:3b",
            "setup_dismissed": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["google_client_id"] == "cid-123"
    assert body["has_google_client_secret"] is True
    assert "secret-xyz" not in str(body)
    assert body["llm_model"] == "ollama/qwen2.5:3b"
    assert (tmp_path / "settings.json").exists()


def test_token_encryption_roundtrips():
    secret = "ya29.fake-access-token"
    assert decrypt(encrypt(secret)) == secret


def test_encrypt_empty_string_is_empty():
    assert encrypt("") == ""
    assert decrypt("") == ""


def test_classify_video_tag_is_noop_without_llm_model():
    from app.llm import classify_video_tag

    assert classify_video_tag("Some title", "some description") == ""


def test_script_studio_branches_by_create_as():
    from app.database import Base, SessionLocal, engine
    from app.models import ContentAsset

    Base.metadata.create_all(bind=engine)

    # No script and no video url -> rejected.
    resp = client.post("/api/scripts", json={"create_as": "ai_video"})
    assert resp.status_code == 400

    # Facecam + script text -> returns draft asset with next_view == "record".
    resp = client.post("/api/scripts", json={"script_text": "hello world", "create_as": "facecam"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["next_view"] == "record"
    assert body["asset"]["source_type"] == "facecam_recording"

    # Video URL only -> queued video_to_script asset.
    resp = client.post(
        "/api/scripts",
        json={"video_url": "https://youtube.com/watch?v=abc", "create_as": "ai_video"},
    )
    assert resp.status_code == 200
    db = SessionLocal()
    try:
        asset = (
            db.query(ContentAsset)
            .filter_by(source_type="video_to_script")
            .order_by(ContentAsset.id.desc())
            .first()
        )
        assert asset is not None
        assert asset.target_output == "ai_video"
    finally:
        db.close()


def test_save_recording_goes_to_workspace_folder(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.media_store import list_workspace, save_recording

    monkeypatch.setattr(get_settings(), "workspace_dir", str(tmp_path))
    path = save_recording(7, b"fake webm bytes", "My First Video!", "hello script")

    assert path == str(tmp_path / "Recordings" / "0007-my-first-video" / "recording.webm")
    assert (tmp_path / "Recordings" / "0007-my-first-video" / "script.txt").read_text() == "hello script"
    items = list_workspace()["items"]
    assert items[0]["category"] == "Recordings" and items[0]["file_count"] == 2


def test_llm_status_when_ollama_is_not_running(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ollama_api_base", "http://127.0.0.1:1")
    body = client.get("/api/llm/status").json()
    assert body["running"] is False and body["models"] == []


def test_system_status_reports_each_check(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ollama_api_base", "http://127.0.0.1:1")
    body = client.get("/api/system").json()
    checks = {c["id"]: c for c in body["checks"]}
    assert {"backend", "database", "folder", "ffmpeg", "ollama", "model", "google"} <= set(checks)
    assert checks["backend"]["status"] == "ok" and checks["database"]["status"] == "ok"
    assert checks["ollama"]["status"] in ("warn", "off")
    assert body["youtube"]["channels"] == []


def test_google_client_json_upload(tmp_path, monkeypatch):
    import json

    import app.config as cfg

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))

    desktop = {"installed": {"client_id": "abc.apps.googleusercontent.com", "client_secret": "GOCSPX-1", "project_id": "p1"}}
    res = client.post("/api/settings/google-json", json={"json_text": json.dumps(desktop)})
    assert res.status_code == 200
    body = res.json()
    assert body["google_client_id"] == "abc.apps.googleusercontent.com"
    assert body["google_configured"] is True and body["warning"] == "" and body["project_id"] == "p1"
    assert "GOCSPX-1" not in str(body)

    web = {"web": {"client_id": "w", "client_secret": "s", "redirect_uris": ["http://localhost/other"]}}
    assert client.post("/api/settings/google-json", json={"json_text": json.dumps(web)}).json()["warning"]

    for bad in ("not json", json.dumps({"type": "service_account"}), json.dumps({"web": {}})):
        assert client.post("/api/settings/google-json", json={"json_text": bad}).status_code == 400


def test_channel_connect_passes_pkce_verifier_to_token_exchange(tmp_path, monkeypatch):
    import base64
    import hashlib
    import urllib.parse

    import app.config as cfg
    from google_auth_oauthlib.flow import Flow

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    client.post("/api/settings", json={"google_client_id": "cid", "google_client_secret": "sec"})

    sess = TestClient(app)  # own cookie jar, like the system browser
    resp = sess.get("/channel/connect", follow_redirects=False)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(resp.headers["location"]).query)

    seen = {}

    def fake_fetch_token(self, **kwargs):
        seen["verifier"] = self.code_verifier
        raise RuntimeError("stop before network")

    monkeypatch.setattr(Flow, "fetch_token", fake_fetch_token)
    try:
        sess.get("/channel/callback", params={"code": "abc", "state": query["state"][0]})
    except RuntimeError:
        pass

    digest = hashlib.sha256(seen["verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == query["code_challenge"][0]


def test_youtube_profile_helpers():
    from app.youtube.service import build_youtube_studio_url, extract_channel_thumbnail

    info = {
        "snippet": {
            "thumbnails": {
                "default": {"url": "https://yt3.ggpht.com/default.jpg"},
                "medium": {"url": "https://yt3.ggpht.com/medium.jpg"},
            }
        }
    }
    assert extract_channel_thumbnail(info) == "https://yt3.ggpht.com/medium.jpg"
    assert extract_channel_thumbnail({}) == ""
    assert extract_channel_thumbnail({"snippet": {"thumbnails": {"default": {"url": "https://yt3.ggpht.com/d.jpg"}}}}) == "https://yt3.ggpht.com/d.jpg"

    assert build_youtube_studio_url("UC1234567890") == "https://studio.youtube.com/channel/UC1234567890"
    assert build_youtube_studio_url("pending-1-123") == "https://studio.youtube.com/"
    assert build_youtube_studio_url("") == "https://studio.youtube.com/"


def test_ensure_schema_columns_adds_thumbnail_url(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect, text

    import app.database as database

    temp_db = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with temp_db.begin() as conn:
        conn.execute(text("CREATE TABLE youtube_channels (id INTEGER PRIMARY KEY, channel_id VARCHAR(64), channel_title VARCHAR(255))"))

    monkeypatch.setattr(database, "engine", temp_db)
    database.ensure_schema_columns()
    database.ensure_schema_columns()  # idempotent

    cols = {c["name"] for c in inspect(temp_db).get_columns("youtube_channels")}
    assert "thumbnail_url" in cols
    temp_db.dispose()


def test_bootstrap_and_channel_api_expose_profile_and_studio_url():
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    created_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_TEST_SIDEBAR_1",
            channel_title="Test Creator",
            thumbnail_url="https://yt3.ggpht.com/avatar.jpg",
        )
        db.add(ch)
        db.commit()
        db.refresh(ch)
        created_id = ch.id

        boot = client.get("/api/bootstrap").json()
        matched = [c for c in boot["channels"] if c["id"] == created_id]
        assert len(matched) == 1
        assert matched[0]["channel_title"] == "Test Creator"
        assert matched[0]["thumbnail_url"] == "https://yt3.ggpht.com/avatar.jpg"
        assert matched[0]["studio_url"] == "https://studio.youtube.com/channel/UC_TEST_SIDEBAR_1"
        assert matched[0]["is_syncing"] is False

        ch_resp = client.get("/api/channel").json()
        ch_matched = [c for c in ch_resp["channels"] if c["id"] == created_id]
        assert len(ch_matched) == 1
        assert ch_matched[0]["thumbnail_url"] == "https://yt3.ggpht.com/avatar.jpg"
        assert ch_matched[0]["studio_url"] == "https://studio.youtube.com/channel/UC_TEST_SIDEBAR_1"
    finally:
        if created_id is not None:
            row = db.get(YouTubeChannel, created_id)
            if row is not None:
                db.delete(row)
                db.commit()
        db.close()


def test_database_export_and_import_flow(tmp_path, monkeypatch):
    import sqlite3
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.config as cfg
    import app.database as database
    import app.db_backup as db_backup
    from app.models import User, YouTubeChannel

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    live_file = tmp_path / "creator_studio.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{live_file}")

    test_engine = create_engine(f"sqlite:///{live_file}", connect_args={"check_same_thread": False})
    test_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "SessionLocal", test_session)
    monkeypatch.setattr(db_backup, "engine", test_engine)
    monkeypatch.setattr(db_backup, "SessionLocal", test_session)
    database.Base.metadata.create_all(bind=test_engine)

    # Seed one user and channel into live DB
    s = test_session()
    u = User(google_id="g1", email="u@test.local", name="Owner")
    s.add(u)
    s.flush()
    s.add(
        YouTubeChannel(
            owner_id=u.id,
            channel_id="UC_EXPORT_1",
            channel_title="Exported Channel",
            refresh_token_enc="not-decryptable-on-this-machine",
        )
    )
    s.commit()
    s.close()

    # Info endpoint reflects seeded data & flags unreadable token
    info_resp = client.get("/api/settings/database/info")
    assert info_resp.status_code == 200
    info = info_resp.json()
    assert info["counts"]["channels"] == 1
    assert info["reconnect_youtube_needed"] is True

    # Export produces a valid SQLite backup file
    export_resp = client.get("/api/settings/database/export")
    assert export_resp.status_code == 200
    assert export_resp.content[:16] == b"SQLite format 3\x00"
    assert "creator-studio-backup-" in export_resp.headers.get("content-disposition", "")

    # Reject non-SQLite upload
    bad_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("bad.db", b"not a database", "application/octet-stream")},
    )
    assert bad_resp.status_code == 400

    # Reject unrelated SQLite file (missing Creator Studio tables)
    other_db = tmp_path / "other.db"
    conn = sqlite3.connect(str(other_db))
    conn.execute("CREATE TABLE random_table (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    wrong_schema_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("other.db", other_db.read_bytes(), "application/octet-stream")},
    )
    assert wrong_schema_resp.status_code == 400

    # Valid import succeeds, creates safety backup, and preserves data
    import_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("backup.db", export_resp.content, "application/octet-stream")},
    )
    assert import_resp.status_code == 200
    body = import_resp.json()
    assert body["ok"] is True
    assert body["counts"]["channels"] == 1
    assert body["reconnect_youtube_needed"] is True
    assert Path(body["backup_path"]).exists()
    test_engine.dispose()


def test_date_filters_and_pagination_helpers():
    import datetime as dt

    from app.date_filters import get_range_cutoff, is_in_range, normalize_range, range_options_payload
    from app.pagination import paginate_items

    assert normalize_range("1Y") == "1y"
    assert normalize_range("invalid") == "all"
    assert [o["key"] for o in range_options_payload()] == ["all", "1y", "6m", "1m", "1w", "today"]

    now = dt.datetime(2026, 6, 15, 14, 30, tzinfo=dt.timezone.utc)
    assert get_range_cutoff("all", now=now) is None
    assert get_range_cutoff("today", now=now) == dt.datetime(2026, 6, 15, 0, 0, tzinfo=dt.timezone.utc)
    assert get_range_cutoff("1w", now=now) == now - dt.timedelta(days=7)
    assert get_range_cutoff("1m", now=now) == now - dt.timedelta(days=30)
    assert get_range_cutoff("6m", now=now) == now - dt.timedelta(days=180)
    assert get_range_cutoff("1y", now=now) == now - dt.timedelta(days=365)

    # Naive SQLite timestamps compare safely against UTC cutoffs.
    cutoff = get_range_cutoff("1w", now=now)
    assert is_in_range(dt.datetime(2026, 6, 14, 12, 0), cutoff) is True
    assert is_in_range(dt.datetime(2026, 6, 1, 12, 0), cutoff) is False

    page_1 = paginate_items(list(range(12)), page=1, page_size=5)
    assert page_1["items"] == [0, 1, 2, 3, 4]
    assert page_1["total"] == 12
    assert page_1["total_pages"] == 3
    assert page_1["has_prev"] is False
    assert page_1["has_next"] is True

    page_last = paginate_items(list(range(12)), page=99, page_size=5)
    assert page_last["page"] == 3
    assert page_last["items"] == [10, 11]
    assert page_last["has_next"] is False

    empty = paginate_items([], page=1, page_size=5)
    assert empty["items"] == []
    assert empty["total_pages"] == 1


def test_sync_interval_setting_validation(tmp_path, monkeypatch):
    import app.config as cfg

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))

    for valid in (0, 5, 15, 60):
        resp = client.post("/api/settings", json={"sync_interval_minutes": valid})
        assert resp.status_code == 200
        assert resp.json()["sync_interval_minutes"] == valid

    bad = client.post("/api/settings", json={"sync_interval_minutes": 7})
    assert bad.status_code == 400


def test_dashboard_and_channel_range_and_pagination():
    import datetime as dt

    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import BackgroundJob, VideoStatsSnapshot, YouTubeChannel, YouTubeVideo

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    created_channel_id = None
    created_job_id = None
    now = dt.datetime.now(dt.timezone.utc)
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_TEST_ANALYTICS_1",
            channel_title="Analytics Channel",
            last_synced_at=now - dt.timedelta(minutes=5),
        )
        db.add(ch)
        db.flush()
        created_channel_id = ch.id

        # 3 recent videos across 3 tags + 1 old video (>1 year ago)
        videos = [
            YouTubeVideo(channel_id=ch.id, video_id="vid_recent_1", title="AI Tutorial", content_tag="tutorial", view_count=1000, like_count=100, comment_count=10, published_at=now),
            YouTubeVideo(channel_id=ch.id, video_id="vid_recent_2", title="Funny Short", content_tag="funny", view_count=500, like_count=50, comment_count=5, published_at=now - dt.timedelta(days=2)),
            YouTubeVideo(channel_id=ch.id, video_id="vid_recent_3", title="Daily Vlog", content_tag="vlog", view_count=300, like_count=20, comment_count=2, published_at=now - dt.timedelta(days=3)),
            YouTubeVideo(channel_id=ch.id, video_id="vid_old_1", title="Old Video", content_tag="other", view_count=9000, like_count=900, comment_count=90, published_at=now - dt.timedelta(days=500)),
        ]
        db.add_all(videos)
        db.flush()
        db.add(VideoStatsSnapshot(video_id=videos[0].id, snapshot_date=now.date(), view_count=1000, like_count=100, comment_count=10))

        job = BackgroundJob(task_name="test_range_job", related_kind="youtube_channel", related_id=ch.id, status="succeeded")
        db.add(job)
        db.commit()
        db.refresh(job)
        created_job_id = job.id

        dash = client.get("/api/dashboard?range=1w&tags_page=1&tags_page_size=2&assets_page=1&assets_page_size=2").json()
        assert dash["range"] == "1w"
        assert dash["channel_summary"]["video_count"] >= 3
        assert dash["channel_summary"]["tag_breakdown_page"]["page_size"] == 2
        assert len(dash["channel_summary"]["tag_breakdown_page"]["items"]) == 2
        assert dash["channel_summary"]["last_synced_at"] is not None
        assert any(j["task_name"] == "test_range_job" for j in dash["recent_jobs"])

        dash_all = client.get("/api/dashboard?range=all").json()
        assert dash_all["channel_summary"]["total_views"] >= dash["channel_summary"]["total_views"] + 9000

        ch_api = client.get("/api/channel?range=1w&videos_page=1&videos_page_size=2&tags_page=1&tags_page_size=2").json()
        matched = [c for c in ch_api["channels"] if c["id"] == created_channel_id][0]
        assert matched["videos_page"]["total"] == 3
        assert len(matched["videos_page"]["items"]) == 2
        assert matched["videos_page"]["total_pages"] == 2
        assert matched["breakdown_page"]["total"] == 3
        assert len(matched["breakdown_page"]["items"]) == 2

        ch_tag = client.get("/api/channel?range=1w&tag=tutorial").json()
        matched_tag = [c for c in ch_tag["channels"] if c["id"] == created_channel_id][0]
        assert [v["video_id"] for v in matched_tag["videos"]] == ["vid_recent_1"]

        # Pagination envelopes present on secondary list APIs too
        assert "ideas_page" in client.get("/api/sources?page=1&page_size=5").json()
        assert "jobs_page" in client.get("/api/jobs?page=1&page_size=5").json()
        assert "assets_page" in client.get("/api/copyright?page=1&page_size=5").json()
    finally:
        if created_job_id is not None:
            j = db.get(BackgroundJob, created_job_id)
            if j is not None:
                db.delete(j)
        if created_channel_id is not None:
            row = db.get(YouTubeChannel, created_channel_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_database_export_and_import_flow(tmp_path, monkeypatch):
    import sqlite3
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.config as cfg
    import app.database as database
    import app.db_backup as db_backup
    from app.models import User, YouTubeChannel

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    live_file = tmp_path / "creator_studio.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{live_file}")

    test_engine = create_engine(f"sqlite:///{live_file}", connect_args={"check_same_thread": False})
    test_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "SessionLocal", test_session)
    monkeypatch.setattr(db_backup, "engine", test_engine)
    monkeypatch.setattr(db_backup, "SessionLocal", test_session)
    database.Base.metadata.create_all(bind=test_engine)

    # Seed one user and channel into live DB
    s = test_session()
    u = User(google_id="g1", email="u@test.local", name="Owner")
    s.add(u)
    s.flush()
    s.add(
        YouTubeChannel(
            owner_id=u.id,
            channel_id="UC_EXPORT_1",
            channel_title="Exported Channel",
            refresh_token_enc="not-decryptable-on-this-machine",
        )
    )
    s.commit()
    s.close()

    # Info endpoint reflects seeded data & flags unreadable token
    info_resp = client.get("/api/settings/database/info")
    assert info_resp.status_code == 200
    info = info_resp.json()
    assert info["counts"]["channels"] == 1
    assert info["reconnect_youtube_needed"] is True

    # Export produces a valid SQLite backup file
    export_resp = client.get("/api/settings/database/export")
    assert export_resp.status_code == 200
    assert export_resp.content[:16] == b"SQLite format 3\x00"
    assert "creator-studio-backup-" in export_resp.headers.get("content-disposition", "")

    # Reject non-SQLite upload
    bad_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("bad.db", b"not a database", "application/octet-stream")},
    )
    assert bad_resp.status_code == 400

    # Reject unrelated SQLite file (missing Creator Studio tables)
    other_db = tmp_path / "other.db"
    conn = sqlite3.connect(str(other_db))
    conn.execute("CREATE TABLE random_table (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    wrong_schema_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("other.db", other_db.read_bytes(), "application/octet-stream")},
    )
    assert wrong_schema_resp.status_code == 400

    # Valid import succeeds, creates safety backup, and preserves data
    import_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("backup.db", export_resp.content, "application/octet-stream")},
    )
    assert import_resp.status_code == 200
    body = import_resp.json()
    assert body["ok"] is True
    assert body["counts"]["channels"] == 1
    assert body["reconnect_youtube_needed"] is True
    assert Path(body["backup_path"]).exists()
    test_engine.dispose()


def test_scheduler_enqueues_only_stale_channels(tmp_path, monkeypatch):
    import datetime as dt

    import app.config as cfg
    import app.scheduler as scheduler
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    client.post(
        "/api/settings",
        json={
            "google_client_id": "cid",
            "google_client_secret": "sec",
            "sync_interval_minutes": 15,
        },
    )

    queued: list[int] = []
    monkeypatch.setattr(scheduler, "enqueue", lambda fn, cid: queued.append(cid))

    db = SessionLocal()
    now = dt.datetime.now(dt.timezone.utc)
    fresh_id = stale_id = None
    try:
        user = get_or_create_desktop_user(db)
        fresh = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_SCHED_FRESH",
            channel_title="Fresh",
            refresh_token_enc="tok",
            last_synced_at=now - dt.timedelta(minutes=5),
        )
        stale = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_SCHED_STALE",
            channel_title="Stale",
            refresh_token_enc="tok",
            last_synced_at=now - dt.timedelta(minutes=30),
        )
        db.add_all([fresh, stale])
        db.commit()
        db.refresh(fresh)
        db.refresh(stale)
        fresh_id, stale_id = fresh.id, stale.id

        result = scheduler.run_due_channel_syncs(now=now)
        assert stale_id in result
        assert fresh_id not in result
        assert stale_id in queued

        # Manual-only interval (0) never enqueues
        queued.clear()
        client.post("/api/settings", json={"sync_interval_minutes": 0})
        assert scheduler.run_due_channel_syncs(now=now) == []
        assert queued == []
    finally:
        for cid in (fresh_id, stale_id):
            if cid is not None:
                row = db.get(YouTubeChannel, cid)
                if row is not None:
                    db.delete(row)
        db.commit()
        db.close()


def test_database_export_and_import_flow(tmp_path, monkeypatch):
    import sqlite3
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.config as cfg
    import app.database as database
    import app.db_backup as db_backup
    from app.models import User, YouTubeChannel

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    live_file = tmp_path / "creator_studio.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{live_file}")

    test_engine = create_engine(f"sqlite:///{live_file}", connect_args={"check_same_thread": False})
    test_session = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database, "SessionLocal", test_session)
    monkeypatch.setattr(db_backup, "engine", test_engine)
    monkeypatch.setattr(db_backup, "SessionLocal", test_session)
    database.Base.metadata.create_all(bind=test_engine)

    # Seed one user and channel into live DB
    s = test_session()
    u = User(google_id="g1", email="u@test.local", name="Owner")
    s.add(u)
    s.flush()
    s.add(
        YouTubeChannel(
            owner_id=u.id,
            channel_id="UC_EXPORT_1",
            channel_title="Exported Channel",
            refresh_token_enc="not-decryptable-on-this-machine",
        )
    )
    s.commit()
    s.close()

    # Info endpoint reflects seeded data & flags unreadable token
    info_resp = client.get("/api/settings/database/info")
    assert info_resp.status_code == 200
    info = info_resp.json()
    assert info["counts"]["channels"] == 1
    assert info["reconnect_youtube_needed"] is True

    # Export produces a valid SQLite backup file
    export_resp = client.get("/api/settings/database/export")
    assert export_resp.status_code == 200
    assert export_resp.content[:16] == b"SQLite format 3\x00"
    assert "creator-studio-backup-" in export_resp.headers.get("content-disposition", "")

    # Reject non-SQLite upload
    bad_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("bad.db", b"not a database", "application/octet-stream")},
    )
    assert bad_resp.status_code == 400

    # Reject unrelated SQLite file (missing Creator Studio tables)
    other_db = tmp_path / "other.db"
    conn = sqlite3.connect(str(other_db))
    conn.execute("CREATE TABLE random_table (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    wrong_schema_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("other.db", other_db.read_bytes(), "application/octet-stream")},
    )
    assert wrong_schema_resp.status_code == 400

    # Valid import succeeds, creates safety backup, and preserves data
    import_resp = client.post(
        "/api/settings/database/import",
        files={"file": ("backup.db", export_resp.content, "application/octet-stream")},
    )
    assert import_resp.status_code == 200
    body = import_resp.json()
    assert body["ok"] is True
    assert body["counts"]["channels"] == 1
    assert body["reconnect_youtube_needed"] is True
    assert Path(body["backup_path"]).exists()
    test_engine.dispose()
