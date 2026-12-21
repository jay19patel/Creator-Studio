"""Local disk storage for raw facecam recordings, before they're processed
and uploaded to Drive. Stored under the app's writable data directory so
packaged Mac builds never write inside the read-only .app bundle.
"""

from __future__ import annotations

from pathlib import Path

from app.config import get_settings


def save_recording(asset_id: int, data: bytes, suffix: str = ".webm") -> str:
    media_root = get_settings().data_path / "media" / "facecam"
    media_root.mkdir(parents=True, exist_ok=True)
    target = media_root / f"{asset_id}{suffix}"
    target.write_bytes(data)
    return str(target)
