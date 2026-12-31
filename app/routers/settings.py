from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException

from app.auth.deps import get_current_user
from app.advisor_agent import ALLOWED_ADVISOR_INTERVALS
from app.config import Settings, get_settings, update_user_settings
from app.db_backup import (
    MAX_IMPORT_BYTES,
    DatabaseBackupError,
    DatabaseBusyError,
    cleanup_temp_export,
    export_database_to_temp,
    get_database_info,
    import_sqlite_database,
)
from app.models import User

router = APIRouter(prefix="/api/settings", tags=["settings"])


ALLOWED_SYNC_INTERVALS = (0, 5, 15, 60)
ALLOWED_IDEA_INTERVALS = (0, 360, 1440, 10080)


YOUTUBE_CATEGORIES = {
    "1": "Film & Animation", "2": "Autos & Vehicles", "10": "Music", "15": "Pets & Animals", "17": "Sports",
    "19": "Travel & Events", "20": "Gaming", "22": "People & Blogs", "23": "Comedy", "24": "Entertainment",
    "25": "News & Politics", "26": "Howto & Style", "27": "Education", "28": "Science & Technology",
}
WHISPER_MODELS = {
    "base": "Base: fastest, best for clear English", "small": "Small: better for Hindi and Hinglish",
    "medium": "Medium: slow, more accurate", "large-v3-turbo": "Large turbo: most accurate, needs about 6 GB memory",
}
SECRETS = ("google_client_secret", "openai_api_key", "anthropic_api_key", "gemini_api_key", "elevenlabs_api_key",
           "pexels_api_key", "pixabay_api_key")


class SettingsUpdate(BaseModel):
    clear_secrets: list[str] = []  # names from SECRETS to forget
    youtube_category_id: str | None = None
    whisper_model: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    llm_model: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    elevenlabs_api_key: str | None = None
    pexels_api_key: str | None = None
    pixabay_api_key: str | None = None
    elevenlabs_voice_id: str | None = None
    llm_fallback_model: str | None = None
    ollama_api_base: str | None = None
    ffmpeg_path: str | None = None
    hyperframes_dir: str | None = None
    workspace_dir: str | None = None
    setup_dismissed: bool | None = None
    sync_interval_minutes: int | None = None
    advisor_interval_minutes: int | None = None
    idea_refresh_minutes: int | None = None
    voice_en: str | None = None
    voice_hi: str | None = None
    voice_gu: str | None = None
    voice_mode: str | None = None


def _settings_view(s: Settings) -> dict:
    return {
        "google_client_id": s.google_client_id,
        "has_google_client_secret": bool(s.google_client_secret),
        "google_configured": bool(s.google_client_id and s.google_client_secret),
        "google_redirect_uri": s.google_redirect_uri,
        "base_url": s.base_url,
        "llm_model": s.llm_model,
        "has_openai_key": bool(s.openai_api_key),
        "has_anthropic_key": bool(s.anthropic_api_key),
        "has_gemini_key": bool(s.gemini_api_key),
        "has_elevenlabs_key": bool(s.elevenlabs_api_key),
        "has_pexels_key": bool(s.pexels_api_key),
        "has_pixabay_key": bool(s.pixabay_api_key),
        "elevenlabs_voice_id": s.elevenlabs_voice_id,
        "youtube_category_id": s.youtube_category_id,
        "youtube_categories": YOUTUBE_CATEGORIES,
        "whisper_model": s.whisper_model,
        "whisper_models": WHISPER_MODELS,
        "llm_fallback_model": s.llm_fallback_model,
        "ollama_api_base": s.ollama_api_base,
        "ffmpeg_path": s.ffmpeg_path,
        "ffmpeg_detected": s.effective_ffmpeg_path,
        "hyperframes_dir": s.hyperframes_dir,
        "hyperframes_detected": s.effective_hyperframes_dir,
        "workspace_dir": str(s.workspace_path),
        "data_dir": str(s.data_path),
        "settings_file": str(s.settings_file),
        "has_encryption_key": bool(s.encryption_key),
        "setup_dismissed": s.setup_dismissed,
        "sync_interval_minutes": s.sync_interval_minutes,
        "sync_interval_options": list(ALLOWED_SYNC_INTERVALS),
        "advisor_interval_minutes": s.advisor_interval_minutes,
        "advisor_interval_options": list(ALLOWED_ADVISOR_INTERVALS),
        "idea_refresh_minutes": s.idea_refresh_minutes,
        "voice_en": s.voice_en,
        "voice_hi": s.voice_hi,
        "voice_gu": s.voice_gu,
        "voice_mode": s.voice_mode,
        "idea_refresh_options": list(ALLOWED_IDEA_INTERVALS),
    }


@router.get("")
def read_settings(user: User = Depends(get_current_user)):
    return _settings_view(get_settings())


@router.post("")
def write_settings(payload: SettingsUpdate, user: User = Depends(get_current_user)):
    updates: dict = {}
    for field in (
        "google_client_id",
        "llm_model",
        "llm_fallback_model",
        "elevenlabs_voice_id",
        "ollama_api_base",
        "ffmpeg_path",
        "hyperframes_dir",
        "workspace_dir",
    ):
        val = getattr(payload, field)
        if val is not None:
            updates[field] = val.strip()

    # Secrets: only overwrite if user entered a non-empty value (blank keeps existing secret).
    updates.update({name: "" for name in payload.clear_secrets if name in SECRETS})
    for field, allowed in (("youtube_category_id", YOUTUBE_CATEGORIES), ("whisper_model", WHISPER_MODELS)):
        val = getattr(payload, field)
        if val is not None:
            if val not in allowed:
                raise HTTPException(status_code=400, detail=f"Unknown {field.replace('_', ' ')}.")
            updates[field] = val
    for secret_field in SECRETS:
        val = getattr(payload, secret_field)
        if val is not None and val.strip():
            updates[secret_field] = val.strip()

    if payload.setup_dismissed is not None:
        updates["setup_dismissed"] = payload.setup_dismissed

    if payload.sync_interval_minutes is not None:
        if payload.sync_interval_minutes not in ALLOWED_SYNC_INTERVALS:
            raise HTTPException(
                status_code=400,
                detail=f"Auto-sync interval must be one of: {', '.join(str(x) for x in ALLOWED_SYNC_INTERVALS)} minutes.",
            )
        updates["sync_interval_minutes"] = payload.sync_interval_minutes

    if payload.advisor_interval_minutes is not None:
        if payload.advisor_interval_minutes not in ALLOWED_ADVISOR_INTERVALS:
            raise HTTPException(
                status_code=400,
                detail=f"Advisor interval must be one of: {', '.join(str(x) for x in ALLOWED_ADVISOR_INTERVALS)} minutes.",
            )
        updates["advisor_interval_minutes"] = payload.advisor_interval_minutes

    if payload.idea_refresh_minutes is not None:
        if payload.idea_refresh_minutes not in ALLOWED_IDEA_INTERVALS:
            raise HTTPException(
                status_code=400,
                detail=f"Idea refresh interval must be one of: {', '.join(str(x) for x in ALLOWED_IDEA_INTERVALS)} minutes.",
            )
        updates["idea_refresh_minutes"] = payload.idea_refresh_minutes

    for field in ("voice_en", "voice_hi", "voice_gu"):
        val = getattr(payload, field)
        if val is not None:
            from app.studio_engine.voices import is_known_voice

            if not is_known_voice(val.strip()):
                raise HTTPException(status_code=400, detail=f"Unknown voice '{val}'.")
            updates[field] = val.strip()
    if payload.voice_mode is not None:
        if payload.voice_mode not in ("single", "per_line"):
            raise HTTPException(status_code=400, detail="Voice mode must be 'single' or 'per_line'.")
        updates["voice_mode"] = payload.voice_mode

    updated = update_user_settings(updates)
    return _settings_view(updated)


class GoogleJson(BaseModel):
    json_text: str


@router.post("/google-json")
def import_google_client_json(payload: GoogleJson, user: User = Depends(get_current_user)):
    """Fill Client ID/Secret from the OAuth client JSON downloaded in Google Cloud Console."""
    try:
        data = json.loads(payload.json_text[:50_000])
    except ValueError:
        raise HTTPException(status_code=400, detail="This file is not valid JSON.")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="This file is not valid JSON.")
    if data.get("type") == "service_account":
        raise HTTPException(
            status_code=400,
            detail="This is a service-account key. Create an OAuth client ID (type: Desktop app) and download that JSON instead.",
        )
    kind = "web" if "web" in data else "installed"
    cfg = data.get(kind)
    if not isinstance(cfg, dict) or not cfg.get("client_id") or not cfg.get("client_secret"):
        raise HTTPException(
            status_code=400,
            detail="No client_id / client_secret found. Download the OAuth client JSON from Google Cloud Console > APIs & Services > Credentials.",
        )
    updated = update_user_settings(
        {"google_client_id": str(cfg["client_id"]).strip(), "google_client_secret": str(cfg["client_secret"]).strip()}
    )
    # Desktop-app clients accept any loopback address; web clients must list ours exactly.
    warning = ""
    if kind == "web" and updated.google_redirect_uri not in cfg.get("redirect_uris", []):
        warning = f"This is a Web client. Add {updated.google_redirect_uri} under Authorized redirect URIs in Google Cloud Console, or use a Desktop app client."
    return {**_settings_view(updated), "client_type": kind, "project_id": cfg.get("project_id", ""), "warning": warning}


@router.get("/database/info")
def database_info(user: User = Depends(get_current_user)):
    """Return local SQLite database file details and row counts."""
    try:
        return get_database_info()
    except DatabaseBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DatabaseBackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/database/export")
def export_database(user: User = Depends(get_current_user)):
    """Download a consistent snapshot backup of the local SQLite database."""
    try:
        temp_path, filename = export_database_to_temp()
    except DatabaseBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DatabaseBackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(
        path=temp_path,
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(cleanup_temp_export, temp_path),
    )


@router.post("/database/import")
def import_database(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    """Validate and import an uploaded Creator Studio SQLite database backup."""
    tmp_path: Path | None = None
    total_bytes = 0
    chunk_size = 1024 * 1024
    try:
        with tempfile.NamedTemporaryFile(prefix="creator-studio-upload-", suffix=".db", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            while True:
                chunk = file.file.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_IMPORT_BYTES:
                    raise HTTPException(status_code=400, detail="Database file exceeds the 250 MB import limit.")
                tmp.write(chunk)
        result = import_sqlite_database(tmp_path)
        from app.routers.dashboard import _PROFILE_REFRESH_ATTEMPTED

        _PROFILE_REFRESH_ATTEMPTED.clear()
        return result
    except DatabaseBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DatabaseBackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        file.file.close()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
