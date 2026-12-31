from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_SETTINGS_CACHE: "Settings | None" = None
_SETTINGS_LOCK = threading.RLock()

_ENV_SYNC_MAP = {
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "elevenlabs_api_key": "ELEVENLABS_API_KEY",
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
    elevenlabs_api_key: str = ""
    pexels_api_key: str = ""  # free stock footage for long videos
    pixabay_api_key: str = ""
    elevenlabs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    ollama_api_base: str = "http://127.0.0.1:11434"
    llm_fallback_model: str = ""  # free local model tried when the main one is unset or fails; empty = first installed Ollama model
    ffmpeg_path: str = ""
    hyperframes_dir: str = ""  # optional; defaults to STUDIO_HYPERFRAMES_DIR or ../Hello-Guys/hyperframes
    workspace_dir: str = ""  # visible folder for recordings/videos; empty = ~/Documents/Creator Studio
    youtube_category_id: str = "28"  # YouTube's category for uploads; 28 = Science & Technology
    whisper_model: str = "base"  # base | small | medium | large-v3-turbo: bigger is slower but hears Hindi better
    sync_interval_minutes: int = 60  # 0 = manual only, 5 | 15 | 60 = background auto-sync interval
    advisor_interval_minutes: int = 360  # 0 = manual only, 60 | 360 | 1440 = advisor brief schedule
    # Narration voices (Settings -> Voices). voice_mode: "single" = one voice for the whole video, picked by
    # the script's main language; "per_line" = each sentence gets the voice of its own language (mixed scripts).
    voice_en: str = "chatterbox"
    voice_hi: str = "chatterbox"
    voice_gu: str = "gu-IN-DhwaniNeural"  # Chatterbox has no Gujarati
    voice_mode: str = "single"
    # The user's own recorded voices: [{"id", "name", "engine": "chatterbox" (local clone) | absent (ElevenLabs)}]
    my_voices: list[dict] = []
    chatterbox_url: str = "http://127.0.0.1:8765"  # the local voice server; started on first use (make voice)
    chatterbox_venv: str = "~/chatterbox-venv"
    idea_refresh_minutes: int = 0  # 0 = manual only, 360 | 1440 | 10080 = Growth agent idea re-ranking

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

    @property
    def effective_hyperframes_dir(self) -> str:
        """Resolve a HyperFrames installation directory (setting, env, or sibling Hello-Guys)."""
        candidates = [
            self.hyperframes_dir,
            os.environ.get("STUDIO_HYPERFRAMES_DIR", ""),
            str(Path(__file__).resolve().parents[2] / "Hello-Guys" / "hyperframes"),
        ]
        for raw in candidates:
            if not raw:
                continue
            cand = Path(raw).expanduser().resolve()
            if (cand / "node_modules" / ".bin" / "hyperframes").exists():
                return str(cand)
        return ""


def _read_json_settings(path: Path) -> dict:
    """Saved settings, or {} on first launch. A damaged file is moved aside, never overwritten: it may hold
    the only copy of the user's API keys and encryption key."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    kept = path.with_name(f"{path.name}.damaged-{int(time.time())}")
    path.replace(kept)
    logger.error("Settings file was damaged. It was kept as %s", kept)
    return {}


def _write_json_settings(path: Path, data: dict) -> None:
    """Atomically write settings.json with owner-only (0600) permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _sync_llm_env(s: Settings) -> None:
    for field_name, env_name in _ENV_SYNC_MAP.items():
        val = getattr(s, field_name, "")
        if val:
            os.environ[env_name] = val
        else:
            os.environ.pop(env_name, None)  # a key removed in Settings must stop working at once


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
    with _SETTINGS_LOCK:
        if _SETTINGS_CACHE is None:
            _SETTINGS_CACHE = _build_settings()
        return _SETTINGS_CACHE


def update_user_settings(updates: dict) -> Settings:
    """Persist UI-configured settings to userData/settings.json and reload cache."""
    global _SETTINGS_CACHE
    with _SETTINGS_LOCK:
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
