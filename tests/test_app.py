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


def test_script_studio_branches_by_create_as(monkeypatch):
    monkeypatch.setattr("app.routers.script_video.enqueue", lambda *_a, **_k: None)  # no real download behind the other tests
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


def test_section_regenerate_all_sections_with_feedback():
    from app.auth.deps import get_or_create_desktop_user
    from app.channel_analysis import SUPPORTED_SECTIONS, analyze_channel_profile
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel, YouTubeVideo

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_SEC_REGEN",
            channel_title="NJ Tech Studio",
            handle="@NJTechStudio",
            description="Short dev intro.",
            keywords="python, coding",
            profile_synced_at=None,
        )
        db.add(ch)
        db.flush()
        ch_id = ch.id
        db.add(YouTubeVideo(channel_id=ch.id, video_id="sr1", title="FastAPI AI Agent Tutorial", content_tag="tutorial", view_count=5000, duration_seconds=45))
        db.commit()

        # Every analysis check exposes a valid section key for the UI Regenerate button.
        report = analyze_channel_profile(ch)
        assert all(c["section"] in SUPPORTED_SECTIONS for c in report["checks"])

        # Reject unknown section
        assert client.post(f"/api/channel-profile/{ch_id}/regenerate-section", json={"section": "unknown"}).status_code == 400

        # Test feedback-driven regeneration across every section
        for sec, fb in (
            ("description", "write in Hinglish"),
            ("keywords", "add fastapi and automation"),
            ("cta", "add Instagram link"),
            ("schedule", "daily shorts"),
            ("banner", "midnight neon dark theme"),
            ("alignment", "focus on top videos"),
            ("sections", "put shorts first"),
        ):
            resp = client.post(
                f"/api/channel-profile/{ch_id}/regenerate-section",
                json={"section": sec, "feedback": fb},
            )
            assert resp.status_code == 200
            r = resp.json()["result"]
            assert r["section"] == sec
            assert r["generated_value"]

        # Verify specific feedback took effect in deterministic mode
        desc_h = client.post(
            f"/api/channel-profile/{ch_id}/regenerate-section",
            json={"section": "description", "feedback": "write in Hinglish"},
        ).json()["result"]["generated_value"]
        assert "swagat" in desc_h.lower() or "hinglish" in desc_h.lower() or "subscribe" in desc_h.lower()

        ban_r = client.post(
            f"/api/channel-profile/{ch_id}/regenerate-section",
            json={"section": "banner", "feedback": "dark neon theme"},
        ).json()["result"]
        assert ban_r["recommended_theme"] == "midnight_neon"
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()
def test_jobs_status_filter_keeps_global_counts():
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import BackgroundJob

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    created_ids: list[int] = []
    try:
        rows = [
            BackgroundJob(task_name="jf_running", status="running"),
            BackgroundJob(task_name="jf_ok", status="succeeded"),
            BackgroundJob(task_name="jf_fail", status="failed", error="boom"),
            BackgroundJob(task_name="jf_stub", status="needs_implementation"),
        ]
        db.add_all(rows)
        db.commit()
        created_ids = [r.id for r in rows]

        all_resp = client.get("/api/jobs?status=all&page_size=50").json()
        run_resp = client.get("/api/jobs?status=running&page_size=50").json()
        ok_resp = client.get("/api/jobs?status=succeeded&page_size=50").json()
        bad_resp = client.get("/api/jobs?status=failed_or_stub&page_size=50").json()

        # Global counts stay identical across every filter view.
        assert run_resp["job_counts"] == all_resp["job_counts"]
        assert ok_resp["job_counts"] == all_resp["job_counts"]
        assert bad_resp["job_counts"] == all_resp["job_counts"]

        assert any(j["task_name"] == "jf_running" for j in run_resp["jobs"])
        assert all(j["status"] == "running" for j in run_resp["jobs"])
        assert all(j["status"] == "succeeded" for j in ok_resp["jobs"])
        assert all(j["status"] in ("failed", "needs_implementation") for j in bad_resp["jobs"])
        assert {j["task_name"] for j in bad_resp["jobs"]} >= {"jf_fail", "jf_stub"}
    finally:
        for jid in created_ids:
            row = db.get(BackgroundJob, jid)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_trends_api_caches_results(monkeypatch):
    import app.routers.trends as trends_router
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    trends_router._TRENDS_CACHE.clear()

    calls = {"trending": 0}

    class FakeYT:
        def __init__(self, channel, db):
            pass

        def fetch_trending_videos(self, region_code="IN", max_results=24, video_category_id=""):
            calls["trending"] += 1
            return [
                {"video_id": "s1", "title": "Viral AI Short", "description": "desc", "channel_title": "Ch1", "thumbnail_url": "", "published_at": "2026-12-21T00:00:00Z", "duration_seconds": 35, "is_short": True, "view_count": 50000, "like_count": 2000, "comment_count": 100, "tags": [], "watch_url": "https://www.youtube.com/watch?v=s1"},
                {"video_id": "l1", "title": "Long Guide", "description": "desc", "channel_title": "Ch2", "thumbnail_url": "", "published_at": "2026-12-20T00:00:00Z", "duration_seconds": 600, "is_short": False, "view_count": 10000, "like_count": 500, "comment_count": 20, "tags": [], "watch_url": "https://www.youtube.com/watch?v=l1"},
            ]

    monkeypatch.setattr(trends_router, "YouTubeService", FakeYT)

    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(owner_id=user.id, channel_id="UC_TREND_TEST", channel_title="Trend Ch")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        ch_id = ch.id

        r1 = client.get("/api/trends?mode=trending&kind=short&region=IN").json()
        r2 = client.get("/api/trends?mode=trending&kind=short&region=IN").json()
        assert r1["connected"] is True
        assert [i["video_id"] for i in r1["items"]] == ["s1"]
        assert "focus_topics" in r1
        assert r1["cached"] is False
        assert r2["cached"] is True
        assert calls["trending"] == 1  # second call served from cache
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_channel_profile_analysis_save_and_push(monkeypatch):
    import app.routers.channel_profile as cp_router
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel, YouTubeVideo
    from app.youtube.service import YouTubePermissionError

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_PROFILE_TEST",
            channel_title="Profile Test",
            description="Short",
            keywords="python, cooking",
        )
        db.add(ch)
        db.flush()
        ch_id = ch.id
        db.add(YouTubeVideo(channel_id=ch.id, video_id="pv1", title="Python automation workflow", content_tag="tutorial", view_count=5000))
        db.commit()

        # Local save updates analysis immediately
        save_resp = client.post(
            f"/api/channel-profile/{ch_id}/save",
            json={
                "description": "Weekly Python automation tutorials, AI tools, and coding shorts. Subscribe for new videos every Friday!",
                "keywords": "python, automation, ai tools, coding, shorts",
                "country": "in",
            },
        )
        assert save_resp.status_code == 200
        profile = save_resp.json()["profile"]
        assert profile["country"] == "IN"
        assert "python" in profile["analysis"]["covered_keywords"]
        assert profile["analysis"]["score"] > 0

        # Push handles insufficient scope cleanly with 403
        class DeniedYT:
            def __init__(self, channel, db):
                pass

            def update_channel_branding(self, **kwargs):
                raise YouTubePermissionError("Missing YouTube edit permission. Reconnect your channel once in Settings.")

        monkeypatch.setattr(cp_router, "YouTubeService", DeniedYT)
        push_denied = client.post(f"/api/channel-profile/{ch_id}/push", json={"description": "Updated desc"})
        assert push_denied.status_code == 403
        assert "reconnect" in push_denied.json()["detail"].lower()

        # Push succeeds when edit permission is present
        class AllowedYT:
            def __init__(self, channel, db):
                pass

            def update_channel_branding(self, **kwargs):
                return {"ok": True}

            def fetch_my_channel(self):
                return {
                    "id": "UC_PROFILE_TEST",
                    "snippet": {"title": "Profile Test", "customUrl": "@profiletest", "description": "Live desc"},
                    "brandingSettings": {"channel": {"description": "Live desc", "keywords": "python automation"}, "image": {}},
                    "statistics": {"subscriberCount": "1234", "viewCount": "50000", "videoCount": "12"},
                }

            def fetch_channel_sections(self):
                return [{"id": "s1", "snippet": {"type": "recentUploads", "title": "Recent Uploads", "position": 0}, "contentDetails": {}}]

        monkeypatch.setattr(cp_router, "YouTubeService", AllowedYT)
        push_ok = client.post(f"/api/channel-profile/{ch_id}/push", json={"description": "Live desc"})
        assert push_ok.status_code == 200
        assert push_ok.json()["pushed"] is True
        assert push_ok.json()["profile"]["handle"] == "@profiletest"
        assert push_ok.json()["profile"]["subscriber_count"] == 1234
        assert len(push_ok.json()["profile"]["sections"]) == 1

        # Reject invalid banner content type
        bad_banner = client.post(
            f"/api/channel-profile/{ch_id}/banner",
            files={"file": ("bad.txt", b"not an image", "text/plain")},
        )
        assert bad_banner.status_code == 400
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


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
        assert "jobs_page" in client.get("/api/jobs?page=1&page_size=5").json()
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


def test_banner_normalization_and_brand_regenerate():
    from app.auth.deps import get_or_create_desktop_user
    from app.channel_analysis import analyze_channel_profile
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel, YouTubeVideo
    from app.youtube.service import normalize_banner_url

    raw = "http://yt3.googleusercontent.com/abc123"
    normalized = normalize_banner_url(raw)
    assert normalized.startswith("https://yt3.googleusercontent.com/abc123=w2120")
    already = "https://yt3.googleusercontent.com/abc=w1920-k"
    assert normalize_banner_url(already) == already

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_REGEN_TEST",
            channel_title="NJ Test Studio",
            handle="@NJTestStudio",
            profile_synced_at=None,
        )
        db.add(ch)
        db.flush()
        ch_id = ch.id
        db.add(YouTubeVideo(channel_id=ch.id, video_id="rg1", title="FastAPI Tutorial for Beginners", content_tag="tutorial", view_count=2000))
        db.commit()

        # Unsynced channel should NOT falsely say "No banner detected".
        unsynced_report = analyze_channel_profile(ch)
        banner_check = [c for c in unsynced_report["checks"] if c["label"] == "Channel banner"][0]
        assert banner_check["status"] == "tip"
        assert "not synced" in banner_check["detail"].lower()

        # Regenerate endpoint returns complete brand kit even without an LLM configured.
        resp = client.post(
            f"/api/channel-profile/{ch_id}/regenerate",
            json={"niche": "Python, AI Tools", "audience": "Indian developers", "style": "tech_blue"},
        )
        assert resp.status_code == 200
        brand = resp.json()["brand"]
        assert brand["title"] == "NJ Test Studio"
        assert brand["tagline"]
        assert "NJ Test Studio" in brand["description"]
        assert len(brand["keywords_list"]) >= 5
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_banner_generator_and_rotation_scheduler(tmp_path, monkeypatch):
    import datetime as dt

    from PIL import Image

    import app.config as cfg
    import app.scheduler as scheduler
    from app.auth.deps import get_or_create_desktop_user
    from app.banner_generator import BANNER_HEIGHT, BANNER_WIDTH, pick_next_theme, render_channel_banner_png
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel

    # Render real 2560x1440 PNG headlessly
    out_file = tmp_path / "banner.png"
    rendered = render_channel_banner_png(
        title="NJ Tech Studio",
        tagline="Tutorials • AI Tools • Shorts",
        handle="@NJTechStudio",
        theme_key="midnight_neon",
        output_path=out_file,
    )
    assert rendered.exists()
    with Image.open(rendered) as img:
        assert img.size == (BANNER_WIDTH, BANNER_HEIGHT)

    # Theme rotation cycles cleanly
    t1, i1 = pick_next_theme(0)
    assert i1 == 1 and t1 == "midnight_neon"

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    client.post("/api/settings", json={"google_client_id": "cid", "google_client_secret": "sec"})

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    queued: list[int] = []
    monkeypatch.setattr(scheduler, "enqueue", lambda fn, cid: queued.append(cid))

    db = SessionLocal()
    now = dt.datetime.now(dt.timezone.utc)
    due_id = fresh_id = off_id = None
    try:
        user = get_or_create_desktop_user(db)
        due = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_BAN_DUE",
            channel_title="Due Ch",
            refresh_token_enc="tok",
            banner_rotation_days=30,
            banner_last_updated_at=now - dt.timedelta(days=31),
        )
        fresh = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_BAN_FRESH",
            channel_title="Fresh Ch",
            refresh_token_enc="tok",
            banner_rotation_days=30,
            banner_last_updated_at=now - dt.timedelta(days=5),
        )
        off = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_BAN_OFF",
            channel_title="Off Ch",
            refresh_token_enc="tok",
            banner_rotation_days=0,
        )
        db.add_all([due, fresh, off])
        db.commit()
        due_id, fresh_id, off_id = due.id, fresh.id, off.id

        # Schedule endpoint validation & persistence
        assert client.post(f"/api/channel-profile/{due_id}/banner-schedule", json={"banner_rotation_days": 12}).status_code == 400
        ok_resp = client.post(
            f"/api/channel-profile/{due_id}/banner-schedule",
            json={"banner_rotation_days": 30, "banner_tagline": "Build Smarter"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["profile"]["banner_rotation_days"] == 30
        assert ok_resp.json()["profile"]["banner_tagline"] == "Build Smarter"

        result = scheduler.run_due_banner_refreshes(now=now)
        assert due_id in result
        assert fresh_id not in result
        assert off_id not in result
        assert due_id in queued
    finally:
        for cid in (due_id, fresh_id, off_id):
            if cid is not None:
                row = db.get(YouTubeChannel, cid)
                if row is not None:
                    db.delete(row)
        db.commit()
        db.close()


def test_focus_topics_save_and_reset():
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import YouTubeChannel

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_FOCUS_TEST",
            channel_title="Tech Focus Ch",
            description="Python tutorials, FastAPI, AI tools, and algo trading.",
            keywords="python, fastapi, trading",
        )
        db.add(ch)
        db.commit()
        db.refresh(ch)
        ch_id = ch.id

        # Auto-derived topics come from YouTube keywords + description
        prof = client.get("/api/channel-profile").json()["channels"]
        matched_prof = [p for p in prof if p["id"] == ch_id][0]
        assert "python" in matched_prof["focus_topics"]
        assert matched_prof["focus_topics_is_custom"] is False

        # Save custom focus topics & verify persistence
        upd = client.post(
            f"/api/channel-profile/{ch_id}/focus-topics",
            json={"topics": ["python", "algo trading"], "reset_to_default": False},
        ).json()["profile"]
        assert upd["focus_topics_is_custom"] is True
        assert upd["focus_topics"] == ["python", "algo trading"]

        # Reset returns to auto-derived topics from YouTube description/keywords
        rst = client.post(f"/api/channel-profile/{ch_id}/focus-topics", json={"reset_to_default": True}).json()["profile"]
        assert rst["focus_topics_is_custom"] is False
    finally:
        if ch_id is not None:
            row = db.get(YouTubeChannel, ch_id)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_pending_channel_merge_and_job_rollback_on_error():
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.jobs import track_job
    from app.models import BackgroundJob, YouTubeChannel
    from app.tasks import _merge_if_duplicate_channel

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    kept_id = dup_id = job_id = None
    try:
        user = get_or_create_desktop_user(db)
        kept = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_MERGE_REAL",
            channel_title="Real Ch",
            access_token_enc="old-access",
            refresh_token_enc="old-refresh",
        )
        dup = YouTubeChannel(
            owner_id=user.id,
            channel_id="pending-merge-999",
            channel_title="(syncing...)",
            access_token_enc="new-access",
            refresh_token_enc="new-refresh",
        )
        db.add_all([kept, dup])
        db.commit()
        kept_id, dup_id = kept.id, dup.id

        merged = _merge_if_duplicate_channel(
            db,
            dup,
            {"id": "UC_MERGE_REAL", "snippet": {"title": "Real Ch Updated"}},
            sections=[],
        )
        assert merged.id == kept_id
        assert merged.access_token_enc == "new-access"
        assert merged.refresh_token_enc == "new-refresh"
        assert db.get(YouTubeChannel, dup_id) is None
        dup_id = None

        # Verify track_job records status="failed" cleanly even if DB raises during the task.
        try:
            with track_job(db, task_name="test_rollback_job", related_kind="test") as job:
                job_id = job.id
                db.add(YouTubeChannel(owner_id=user.id, channel_id="UC_MERGE_REAL", channel_title="Dup"))
                db.commit()
        except Exception:
            pass
        failed_job = db.get(BackgroundJob, job_id)
        assert failed_job is not None
        assert failed_job.status == "failed"
        assert failed_job.finished_at is not None
    finally:
        if job_id is not None:
            j = db.get(BackgroundJob, job_id)
            if j is not None:
                db.delete(j)
        for cid in (kept_id, dup_id):
            if cid is not None:
                r = db.get(YouTubeChannel, cid)
                if r is not None:
                    db.delete(r)
        db.commit()
        db.close()


def test_scripts_list_pagination_edit_and_delete():
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import ContentAsset

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    created_ids: list[int] = []
    try:
        user = get_or_create_desktop_user(db)
        for idx in range(3):
            a = ContentAsset(
                owner_id=user.id,
                title=f"Unit Script {idx}",
                kind="short",
                source_type="facecam_recording",
                script_text="One two three four five six seven eight nine ten.",
                status="draft",
            )
            db.add(a)
            db.flush()
            created_ids.append(a.id)
        db.commit()

        page_resp = client.get("/api/scripts?kind=facecam&q=Unit%20Script&page=1&page_size=2").json()
        assert page_resp["scripts_page"]["total"] == 3
        assert page_resp["scripts_page"]["total_pages"] == 2
        assert len(page_resp["scripts"]) == 2
        assert page_resp["scripts"][0]["word_count"] == 10
        assert page_resp["scripts"][0]["estimated_seconds"] == 4

        target_id = created_ids[0]
        detail = client.get(f"/api/scripts/{target_id}")
        assert detail.status_code == 200
        assert detail.json()["script"]["title"] == "Unit Script 0"
        upd = client.patch(
            f"/api/scripts/{target_id}",
            json={
                "title": "Updated Unit Script",
                "script_text": "Updated body text here.",
                "kind": "long",
                "source_type": "script",
                "style": "explainer",
                "source_url": "https://youtube.com/watch?v=abc",
                "status": "queued",
            },
        )
        assert upd.status_code == 200
        assert upd.json()["script"]["title"] == "Updated Unit Script"
        assert upd.json()["script"]["word_count"] == 4
        assert upd.json()["script"]["kind"] == "long"
        assert upd.json()["script"]["source_type"] == "script"
        assert upd.json()["script"]["style"] == "explainer"
        assert upd.json()["script"]["status"] == "queued"

        dl = client.delete(f"/api/scripts/{target_id}")
        assert dl.status_code == 200
        created_ids.remove(target_id)
        assert db.get(ContentAsset, target_id) is None
    finally:
        for aid in created_ids:
            row = db.get(ContentAsset, aid)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()


def test_advisor_agent_brief_and_scheduler(tmp_path, monkeypatch):
    import datetime as dt

    import app.config as cfg
    import app.scheduler as scheduler
    from app.database import Base, SessionLocal, engine
    from app.models import AdvisorBrief

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    assert client.post("/api/settings", json={"advisor_interval_minutes": 360}).status_code == 200
    assert client.post("/api/settings", json={"advisor_interval_minutes": 17}).status_code == 400

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        # Dashboard auto-returns a single-paragraph advisor brief.
        dash = client.get("/api/dashboard").json()
        assert dash["advisor_brief"] is not None
        assert dash["advisor_brief"]["summary_text"]
        assert "\n" not in dash["advisor_brief"]["summary_text"]
        assert dash["advisor_interval_minutes"] == 360

        # Manual run refreshes brief immediately.
        run = client.post("/api/dashboard/advisor/run").json()
        assert run["ok"] is True
        assert run["advisor_brief"]["summary_text"]

        # Scheduler does NOT enqueue when fresh, DOES enqueue when stale.
        queued: list[int] = []
        monkeypatch.setattr(scheduler, "enqueue", lambda fn, uid: queued.append(uid))
        now = dt.datetime.now(dt.timezone.utc)
        assert scheduler.run_due_advisor_briefs(now=now) == []
        future = now + dt.timedelta(minutes=400)
        assert len(scheduler.run_due_advisor_briefs(now=future)) >= 1
        assert len(queued) >= 1

        # Off (0) never enqueues.
        queued.clear()
        client.post("/api/settings", json={"advisor_interval_minutes": 0})
        assert scheduler.run_due_advisor_briefs(now=future) == []
        assert queued == []
    finally:
        db.query(AdvisorBrief).delete()
        db.commit()
        db.close()


def test_calendar_greenflag_gate_schedule_and_day_stats(tmp_path, monkeypatch):
    import datetime as dt

    import app.routers.calendar as cal_mod
    import app.routers.script_video as sv
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import ContentAsset, YouTubeChannel, YouTubeVideo

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    clean_id = risky_id = ch_id = None
    target_date = dt.date(2099, 12, 22)
    try:
        user = get_or_create_desktop_user(db)
        clean = ContentAsset(
            owner_id=user.id,
            title="Clean Python Short",
            kind="short",
            source_type="script",
            script_text="Three quick Python debugging tips for developers.",
            status="done",
        )
        risky = ContentAsset(
            owner_id=user.id,
            title="Full movie leaked song reupload",
            kind="short",
            source_type="script",
            script_text="Testing flagged check.",
            status="done",
        )
        ch = YouTubeChannel(owner_id=user.id, channel_id="UC_CAL_TEST", channel_title="Cal Test", refresh_token_enc="tok")
        db.add_all([clean, risky, ch])
        db.flush()
        clean_id, risky_id, ch_id = clean.id, risky.id, ch.id
        db.add(
            YouTubeVideo(
                channel_id=ch.id,
                video_id="cal_vid_1",
                title="Published Day Video",
                view_count=1234,
                like_count=100,
                comment_count=12,
                published_at=dt.datetime(2099, 12, 22, 10, 0, tzinfo=dt.timezone.utc),
            )
        )
        db.commit()

        # Cannot schedule before greenflag check passes.
        blocked = client.post(
            f"/api/calendar/schedule/{clean_id}",
            json={"scheduled_for": "2099-12-22T12:30:00Z", "schedule_mode": "local"},
        )
        assert blocked.status_code == 400

        # Risky item gets flagged (no greenflag).
        risky_chk = client.post(f"/api/calendar/check/{risky_id}").json()["asset"]["copyright_check"]
        assert risky_chk["status"] == "flagged"

        # Clean item WITHOUT a rendered video file must be flagged and blocked from scheduling.
        missing_chk = client.post(f"/api/calendar/check/{clean_id}").json()["asset"]["copyright_check"]
        assert missing_chk["status"] == "flagged"
        blocked_no_file = client.post(
            f"/api/calendar/schedule/{clean_id}",
            json={"scheduled_for": "2099-12-22T12:30:00Z", "schedule_mode": "youtube"},
        )
        assert blocked_no_file.status_code == 400

        yt_calls: list[tuple] = []

        class _FakeYT:
            def __init__(self, channel, session):
                pass

            def upload_video(self, file_path, *, publish_at=None, privacy_status="", **_kw):
                yt_calls.append(("upload", privacy_status, publish_at))
                return "YT_CAL_1"

            def schedule_existing_video(self, video_id, publish_at):
                yt_calls.append(("reschedule", video_id, publish_at))

        monkeypatch.setattr(sv, "YouTubeService", _FakeYT)
        monkeypatch.setattr(cal_mod, "YouTubeService", _FakeYT)

        # Once a real video file exists on disk, greenflag clears -> scheduling succeeds.
        dummy_mp4 = tmp_path / "clean_short.mp4"
        dummy_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
        clean.output_path = str(dummy_mp4)
        db.commit()

        clean_chk = client.post(f"/api/calendar/check/{clean_id}").json()["asset"]["copyright_check"]
        assert clean_chk["status"] == "clear"

        # Before scheduling, item is in ready_to_schedule with stage ready_to_upload.
        pre_cal = client.get("/api/calendar?month=2099-12").json()
        ready_item = [a for a in pre_cal["ready_to_schedule"] if a["id"] == clean_id][0]
        assert ready_item["pipeline_stage"] == "ready_to_upload"

        sched = client.post(
            f"/api/calendar/schedule/{clean_id}",
            json={"scheduled_for": "2099-12-22T12:30:00Z", "schedule_mode": "youtube"},
        )
        assert sched.status_code == 200
        assert sched.json()["asset"]["upload_status"] == "scheduled"
        assert sched.json()["asset"]["schedule_mode"] == "youtube"
        assert sched.json()["asset"]["pipeline_stage"] == "scheduled"
        # "youtube" mode really uploads with a publish time, not just a calendar label.
        assert sched.json()["asset"]["youtube_video_id"] == "YT_CAL_1"
        assert yt_calls == [("upload", "private", dt.datetime(2099, 12, 22, 12, 30, tzinfo=dt.timezone.utc))]

        # Once scheduled, item disappears from ready_to_schedule and cannot be double-scheduled.
        post_cal = client.get("/api/calendar?month=2099-12").json()
        assert all(a["id"] != clean_id for a in post_cal["ready_to_schedule"])
        dup_sched = client.post(
            f"/api/calendar/schedule/{clean_id}",
            json={"scheduled_for": "2099-12-23T12:30:00Z", "schedule_mode": "youtube"},
        )
        assert dup_sched.status_code == 400

        # Month and day endpoints return both published video stats and scheduled asset.
        month_resp = client.get("/api/calendar?month=2099-12").json()
        assert "2099-12-22" in month_resp["days"]

        day_resp = client.get(f"/api/calendar/day?date={target_date.isoformat()}").json()
        assert day_resp["stats"]["published_views"] >= 1234
        assert any(a["id"] == clean_id for a in day_resp["scheduled_items"])

        # Removing before publish returns it to ready_to_schedule so it can be picked again.
        un = client.delete(f"/api/calendar/schedule/{clean_id}")
        assert un.status_code == 200
        assert un.json()["asset"]["scheduled_for"] is None
        assert yt_calls[-1] == ("reschedule", "YT_CAL_1", None)  # YouTube must not publish it later
        assert un.json()["asset"]["pipeline_stage"] == "ready_to_upload"
        re_cal = client.get("/api/calendar?month=2099-12").json()
        assert any(a["id"] == clean_id for a in re_cal["ready_to_schedule"])

        # Mark uploaded -> cannot be unscheduled anymore.
        up = client.post(f"/api/calendar/upload-status/{clean_id}", json={"upload_status": "uploaded"})
        assert up.status_code == 200
        assert up.json()["asset"]["upload_status"] == "uploaded"
        assert up.json()["asset"]["pipeline_stage"] == "uploaded"
        assert client.delete(f"/api/calendar/schedule/{clean_id}").status_code == 400
    finally:
        for aid in (clean_id, risky_id):
            if aid is not None:
                row = db.get(ContentAsset, aid)
                if row is not None:
                    db.delete(row)
        if ch_id is not None:
            ch_row = db.get(YouTubeChannel, ch_id)
            if ch_row is not None:
                db.delete(ch_row)
        db.commit()
        db.close()


def test_render_script_video_creates_mp4(tmp_path, monkeypatch):
    from pathlib import Path

    import app.config as cfg
    import app.studio_engine as se
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import BackgroundJob, ContentAsset
    from app.tasks import task_render_script_video

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    client.post("/api/settings", json={"workspace_dir": str(tmp_path / "ws")})

    def _fake_render(asset, *, workspace_dir, channel_handle="@test", channel_name="Test", requested_voice="",
                     music_path=None, sfx_path=None, scene_media=None, look=None):
        out = workspace_dir / "Shorts" / f"{asset.id:04d}-demo" / "video.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"1" * 2048)
        return {"output_path": str(out), "voice_used": "Microsoft Edge · test", "duration_s": 12.5, "scenes_count": 3}

    monkeypatch.setattr(se, "render_short_video", _fake_render)

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    asset_id = empty_id = long_id = None
    try:
        user = get_or_create_desktop_user(db)
        asset = ContentAsset(
            owner_id=user.id,
            title="Unit Render Slide Short",
            kind="short",
            source_type="script",
            script_text="Hook: Stop losing money on unverified algo bots.\nStep 1: Add a daily max loss limit.",
            status="queued",
        )
        empty = ContentAsset(
            owner_id=user.id,
            title="Empty Script Asset",
            kind="short",
            source_type="script",
            script_text="   ",
            status="queued",
        )
        long_vid = ContentAsset(
            owner_id=user.id,
            title="Long Video Rejected",
            kind="long",
            source_type="script",
            script_text="This should be rejected because Shorts only.",
            status="queued",
        )
        db.add_all([asset, empty, long_vid])
        db.commit()
        asset_id, empty_id, long_id = asset.id, empty.id, long_vid.id

        task_render_script_video(asset_id)
        db.expire_all()
        rendered = db.get(ContentAsset, asset_id)
        assert rendered is not None
        assert rendered.status == "done", rendered.error
        out_file = Path(rendered.output_path)
        assert out_file.exists() and out_file.stat().st_size > 1000

        task_render_script_video(empty_id)
        db.expire_all()
        failed = db.get(ContentAsset, empty_id)
        assert failed is not None
        assert failed.status == "failed"

        task_render_script_video(long_id)
        db.expire_all()
        rejected = db.get(ContentAsset, long_id)
        assert rejected is not None
        assert rejected.status == "failed"
        assert "shorts" in rejected.error.lower()

        # API also blocks AI script-to-video creation for long format.
        api_reject = client.post(
            "/api/scripts",
            json={"title": "Too long", "script_text": "hello world", "create_as": "ai_video", "length": "long"},
        )
        assert api_reject.status_code == 400
    finally:
        for aid in (asset_id, empty_id, long_id):
            if aid is not None:
                db.query(BackgroundJob).filter_by(related_kind="content_asset", related_id=aid).delete()
                row = db.get(ContentAsset, aid)
                if row is not None:
                    db.delete(row)
        db.commit()
        db.close()


def test_script_thumbnail_seo_and_youtube_upload(tmp_path, monkeypatch):
    from pathlib import Path

    import app.config as cfg
    import app.routers.script_video as sv
    from app.auth.deps import get_or_create_desktop_user
    from app.database import Base, SessionLocal, engine, ensure_schema_columns
    from app.models import ContentAsset, YouTubeChannel

    monkeypatch.setattr(cfg, "_SETTINGS_CACHE", None)
    monkeypatch.setenv("CREATOR_STUDIO_DATA_DIR", str(tmp_path))
    client.post("/api/settings", json={"workspace_dir": str(tmp_path / "ws"), "llm_model": ""})

    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()

    db = SessionLocal()
    asset_id = ch_id = None
    try:
        user = get_or_create_desktop_user(db)
        ch = YouTubeChannel(
            owner_id=user.id,
            channel_id="UC_UP_TEST",
            channel_title="Upload Test Ch",
            handle="@uploadtest",
            access_token_enc="tok",
            refresh_token_enc="ref",
        )
        asset = ContentAsset(
            owner_id=user.id,
            title="Python Short Demo",
            kind="short",
            source_type="script",
            script_text="Hook: Stop losing trades.\nTip 1: Add risk limits.",
            status="done",
        )
        db.add_all([ch, asset])
        db.commit()
        ch_id, asset_id = ch.id, asset.id

        # Thumbnail card generation works even before video exists
        thumb_resp = client.post(f"/api/scripts/{asset_id}/thumbnail?prefer_frame=false")
        assert thumb_resp.status_code == 200
        thumb_path = Path(thumb_resp.json()["script"]["thumbnail_path"])
        assert thumb_path.exists() and thumb_path.stat().st_size > 1000

        # Auto-fill SEO metadata works deterministically without LLM
        meta_resp = client.post(f"/api/scripts/{asset_id}/generate-metadata")
        assert meta_resp.status_code == 200
        s_data = meta_resp.json()["script"]
        assert "#shorts" in s_data["youtube_description"].lower() or "shorts" in s_data["youtube_tags"].lower()

        # Upload blocked when video file does not exist
        no_vid = client.post(f"/api/scripts/{asset_id}/upload-youtube", json={"visibility": "private"})
        assert no_vid.status_code == 400

        # Write fake MP4 and mock YouTubeService.upload_video
        mp4 = tmp_path / "ws" / "Shorts" / "demo.mp4"
        mp4.parent.mkdir(parents=True, exist_ok=True)
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 512)
        db.get(ContentAsset, asset_id).output_path = str(mp4)
        db.commit()

        class _FakeYT:
            def __init__(self, channel, session):
                pass

            def upload_video(self, file_path, *, title, description="", tags=None, privacy_status="private", publish_at=None, thumbnail_path=None):
                assert file_path == mp4
                assert privacy_status == "unlisted"
                assert thumbnail_path is not None and thumbnail_path.exists()
                return "YT_VID_999"

            def schedule_existing_video(self, video_id, publish_at):
                assert video_id == "YT_VID_999"
                assert publish_at.tzinfo is not None

        monkeypatch.setattr(sv, "YouTubeService", _FakeYT)
        up_resp = client.post(f"/api/scripts/{asset_id}/upload-youtube", json={"visibility": "unlisted"})
        assert up_resp.status_code == 200
        up_body = up_resp.json()
        assert up_body["youtube_video_id"] == "YT_VID_999"
        assert up_body["script"]["upload_status"] == "uploaded"
        assert up_body["script"]["youtube_watch_url"] == "https://www.youtube.com/watch?v=YT_VID_999"

        # Scheduling an already-uploaded video calls schedule_existing_video (publishAt) without re-uploading.
        sched_resp = client.post(
            f"/api/scripts/{asset_id}/upload-youtube",
            json={"scheduled_for": "2099-01-01T12:30:00Z"},
        )
        assert sched_resp.status_code == 200
        assert sched_resp.json()["script"]["upload_status"] == "scheduled"
        assert sched_resp.json()["script"]["youtube_visibility"] == "private"
    finally:
        if asset_id is not None:
            row = db.get(ContentAsset, asset_id)
            if row is not None:
                db.delete(row)
        if ch_id is not None:
            crow = db.get(YouTubeChannel, ch_id)
            if crow is not None:
                db.delete(crow)
        db.commit()
        db.close()
