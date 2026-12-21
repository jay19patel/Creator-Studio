from __future__ import annotations

import json
import os
import secrets
import shutil
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

_SETTINGS_CACHE: "Settings | None" = None

_ENV_SYNC_MAP = {
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "ollama_api_base": "OLLAMA_API_BASE",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    secret_key: str = ""
    encryption_key: str = ""

    creator_studio_data_dir: str = "."
    database_url: str = ""

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://127.0.0.1:8084/channel/callback"
    base_url: str = "http://127.0.0.1:8084"

    desktop_local_mode: bool = True
    setup_dismissed: bool = False

    llm_model: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    ollama_api_base: str = "http://127.0.0.1:11434"
    ffmpeg_path: str = ""
    workspace_dir: str = ""  # visible folder for recordings/videos; empty = ~/Documents/Creator Studio
    sync_interval_minutes: int = 60  # 0 = manual only, 5 | 15 | 60 = background auto-sync interval

    @property
    def data_path(self) -> Path:
        p = Path(self.creator_studio_data_dir).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def workspace_path(self) -> Path:
        return Path(self.workspace_dir or "~/Documents/Creator Studio").expanduser().resolve()

    @property
    def settings_file(self) -> Path:
        return self.data_path / "settings.json"

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_file = self.data_path / "creator_studio.db"
        return f"sqlite:///{db_file}"

    @property
    def effective_ffmpeg_path(self) -> str:
        return self.ffmpeg_path or shutil.which("ffmpeg") or ""


def _read_json_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json_settings(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _sync_llm_env(s: Settings) -> None:
    for field_name, env_name in _ENV_SYNC_MAP.items():
        val = getattr(s, field_name, "")
        if val:
            os.environ[env_name] = val


def _build_settings() -> Settings:
    s = Settings()
    stored = _read_json_settings(s.settings_file)
    dirty = False

    for key, value in stored.items():
        if hasattr(s, key):
            setattr(s, key, value)

    if not s.secret_key:
        s.secret_key = secrets.token_urlsafe(32)
        stored["secret_key"] = s.secret_key
        dirty = True

    if not s.encryption_key:
        s.encryption_key = Fernet.generate_key().decode()
        stored["encryption_key"] = s.encryption_key
        dirty = True

    if dirty:
        _write_json_settings(s.settings_file, stored)

    _sync_llm_env(s)
    return s


def get_settings() -> Settings:
    global _SETTINGS_CACHE
    if _SETTINGS_CACHE is None:
        _SETTINGS_CACHE = _build_settings()
    return _SETTINGS_CACHE


def update_user_settings(updates: dict) -> Settings:
    """Persist UI-configured settings to userData/settings.json and reload cache."""
    global _SETTINGS_CACHE
    current = get_settings()
    stored = _read_json_settings(current.settings_file)
    if "secret_key" not in stored and current.secret_key:
        stored["secret_key"] = current.secret_key
    if "encryption_key" not in stored and current.encryption_key:
        stored["encryption_key"] = current.encryption_key

    for key, value in updates.items():
        if value is not None:
            stored[key] = value

    _write_json_settings(current.settings_file, stored)
    _SETTINGS_CACHE = _build_settings()
    return _SETTINGS_CACHE
