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
    from app.database import Base, engine

    Base.metadata.create_all(bind=engine)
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
    assert body["recommended"]


def test_llm_pull_rejects_bad_model_name():
    assert client.post("/api/llm/pull", json={"model": "x; rm -rf /"}).status_code == 400
