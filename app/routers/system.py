"""One-screen health report for Settings: is every tool the app relies on working?

status: ok (working) | warn (needs attention) | bad (broken) | off (optional, not set up).
`target` is the id of the Settings card that fixes it.
"""

from __future__ import annotations

import os
import shutil
import subprocess

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.config import get_settings
from app.database import engine, get_db
from app.models import User, YouTubeChannel
from app.routers.llm import _installed_app, _list_models
from app.youtube.service import build_youtube_studio_url

router = APIRouter(prefix="/api/system", tags=["system"])


def _check(id: str, label: str, status: str, detail: str, target: str = "") -> dict:
    return {"id": id, "label": label, "status": status, "detail": detail, "target": target}


def _ffmpeg(s) -> dict:
    path = s.effective_ffmpeg_path
    if not path:
        return _check("ffmpeg", "FFmpeg", "warn", "Not found. Needed to cut and render videos. Install: brew install ffmpeg", "adv-card")
    try:
        version = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=5).stdout.splitlines()[0]
        return _check("ffmpeg", "FFmpeg", "ok", version.replace("ffmpeg version ", "Version ").split(" Copyright")[0])
    except Exception:
        return _check("ffmpeg", "FFmpeg", "bad", f"Found at {path} but it does not run.", "adv-card")


def _ollama(s, models: list[dict] | None) -> list[dict]:
    cloud = bool(s.llm_model) and not s.llm_model.startswith("ollama/")
    if models is not None:
        ollama = _check("ollama", "Ollama (local AI)", "ok", f"Running · {len(models)} model{'s' if len(models) != 1 else ''} installed")
    elif _installed_app():
        ollama = _check("ollama", "Ollama (local AI)", "off" if cloud else "warn", "Installed but not running. Open the Ollama app.", "ai-card")
    else:
        ollama = _check("ollama", "Ollama (local AI)", "off" if cloud else "warn", "Not installed. Free download from ollama.com.", "ai-card")

    if not s.llm_model:
        model = _check("model", "AI model", "off", "None selected. Auto-tagging is off.", "ai-card")
    elif s.llm_model.startswith("ollama/") and models is not None and s.llm_model[7:] not in {m["name"] for m in models}:
        model = _check("model", "AI model", "bad", f"{s.llm_model[7:]} is selected but not installed. Run: ollama pull {s.llm_model[7:]}", "ai-card")
    elif s.llm_model.startswith("ollama/") and models is None:
        model = _check("model", "AI model", "bad", f"{s.llm_model[7:]} is selected but Ollama is not running.", "ai-card")
    else:
        model = _check("model", "AI model", "ok", f"Using {s.llm_model}")
    return [ollama, model]


def _folder(s) -> dict:
    probe = s.workspace_path
    while not probe.exists():
        probe = probe.parent
    if not os.access(probe, os.W_OK):
        return _check("folder", "Files folder", "bad", f"Cannot write to {s.workspace_path}. Choose another folder.", "folder-card")
    free_gb = shutil.disk_usage(probe).free / 1e9
    detail = f"{s.workspace_path} · {free_gb:.0f} GB free"
    return _check("folder", "Files folder", "warn" if free_gb < 5 else "ok", detail if free_gb >= 5 else f"{detail}. Low disk space.", "folder-card")


def _indic_text() -> dict:
    from PIL import features

    if features.check("raqm"):
        return _check("indic", "Hindi & Gujarati text", "ok", "Banners and thumbnails join Hindi / Gujarati letters correctly.")
    return _check("indic", "Hindi & Gujarati text", "warn",
                  "Hindi / Gujarati letters may look broken in banners and thumbnails. Install: brew install fribidi, then restart the app.")


def _settings_file(s) -> dict:
    damaged = sorted(s.data_path.glob(f"{s.settings_file.name}.damaged-*"))
    if damaged:
        return _check("settings", "Settings file", "bad",
                      f"The settings file was damaged, so settings were reset. Your old file is kept at {damaged[-1]}. "
                      "Repair it and put it back, or enter your keys again and delete it.")
    return _check("settings", "Settings file", "ok", str(s.settings_file))


def _hyperframes(s) -> dict:
    path = s.effective_hyperframes_dir
    if path:
        return _check("hyperframes", "HyperFrames (AI video)", "ok", path)
    return _check("hyperframes", "HyperFrames (AI video)", "warn",
                  "Not found. Needed to render AI Shorts. Run npm install hyperframes in a folder, then set that folder in Advanced.", "adv-card")


def _database(s) -> dict:
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        return _check("database", "Database", "ok", f"{s.data_path / 'creator_studio.db'}")
    except Exception as exc:
        return _check("database", "Database", "bad", str(exc)[:200])


@router.get("")
def system_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = get_settings()
    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.owner_id == user.id)).scalars().all()
    configured = bool(s.google_client_id and s.google_client_secret)
    if any(c.signin_expired for c in channels):
        google = _check("google", "YouTube / Google", "warn", "Your YouTube sign-in has expired. Press Reconnect YouTube.", "yt-card")
    elif channels:
        titles = ", ".join(c.channel_title for c in channels)
        google = _check("google", "YouTube / Google", "ok", f"Connected: {titles}", "yt-card")
    elif configured:
        google = _check("google", "YouTube / Google", "warn", "Credentials saved but no channel connected yet.", "yt-card")
    else:
        google = _check("google", "YouTube / Google", "off", "Optional. Add a Google Client ID to see channel analytics.", "yt-card")

    models = _list_models(s.ollama_api_base)
    checks = [
        _check("backend", "App backend", "ok", "Running"),
        _database(s),
        _settings_file(s),
        _folder(s),
        _ffmpeg(s),
        _hyperframes(s),
        _indic_text(),
        *_ollama(s, models),
        google,
    ]
    return {
        "checks": checks,
        "needs_attention": sum(1 for c in checks if c["status"] in ("warn", "bad")),
        "youtube": {
            "configured": configured,
            "sync_interval_minutes": s.sync_interval_minutes,
            "channels": [
                {
                    "id": c.id,
                    "title": c.channel_title,
                    "thumbnail_url": c.thumbnail_url or "",
                    "studio_url": build_youtube_studio_url(c.channel_id),
                    "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
                }
                for c in channels
            ],
        },
    }
