from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.deps import get_current_user
from app.config import Settings, get_settings, update_user_settings
from app.models import User

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsUpdate(BaseModel):
    google_client_id: str | None = None
    google_client_secret: str | None = None
    llm_model: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    ollama_api_base: str | None = None
    ffmpeg_path: str | None = None
    workspace_dir: str | None = None
    setup_dismissed: bool | None = None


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
        "ollama_api_base": s.ollama_api_base,
        "ffmpeg_path": s.ffmpeg_path,
        "ffmpeg_detected": s.effective_ffmpeg_path,
        "workspace_dir": str(s.workspace_path),
        "data_dir": str(s.data_path),
        "settings_file": str(s.settings_file),
        "has_encryption_key": bool(s.encryption_key),
        "setup_dismissed": s.setup_dismissed,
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
        "ollama_api_base",
        "ffmpeg_path",
        "workspace_dir",
    ):
        val = getattr(payload, field)
        if val is not None:
            updates[field] = val.strip()

    # Secrets: only overwrite if user entered a non-empty value (blank keeps existing secret).
    for secret_field in (
        "google_client_secret",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
    ):
        val = getattr(payload, secret_field)
        if val is not None and val.strip():
            updates[secret_field] = val.strip()

    if payload.setup_dismissed is not None:
        updates["setup_dismissed"] = payload.setup_dismissed

    updated = update_user_settings(updates)
    return _settings_view(updated)
