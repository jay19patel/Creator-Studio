"""Everything the app makes lands in one visible workspace folder on disk
(default ~/Documents/Creator Studio, changeable in Settings):

    Recordings/0007-my-title/recording.webm + script.txt
    Shorts/ · Videos/ · Reports/   (filled by the render pipelines in app/tasks.py)

The database and settings stay in the app's private data dir; only user-facing
files live here, so they are easy to find, back up, and move.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
from pathlib import Path

from app.config import get_settings

CATEGORIES = ("Recordings", "Shorts", "Videos", "Reports")


def asset_dir(asset_id: int, title: str, category: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "untitled"
    folder = get_settings().workspace_path / category / f"{asset_id:04d}-{slug}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def save_recording(asset_id: int, data: bytes, title: str = "", script: str = "") -> str:
    folder = asset_dir(asset_id, title, "Recordings")
    if script:
        (folder / "script.txt").write_text(script, encoding="utf-8")
    target = folder / "recording.webm"
    target.write_bytes(data)
    return str(target)


def raw_recording(asset_id: int, output_path: str) -> Path | None:
    """The untouched webcam file. Processing points `output_path` at the finished Shorts/.../video.mp4, and
    starting from that again would burn captions and music in twice."""
    if not output_path:
        return None
    current = Path(output_path)
    if current.name != "video.mp4":
        return current if current.is_file() else None
    found = (get_settings().workspace_path / "Recordings").glob(f"{asset_id:04d}-*/recording.webm")
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


def save_cuts(recording: Path, cuts: list[tuple[float, float]] | None) -> None:
    """Keep the approved pause cuts beside the recording, so editing it again gives the same result."""
    path = recording.with_name("cuts.json")
    if cuts is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(json.dumps(cuts), encoding="utf-8")


def load_cuts(recording: Path) -> list[tuple[float, float]] | None:
    try:
        return [(a, b) for a, b in json.loads(recording.with_name("cuts.json").read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return None  # no list, or damaged: fall back to silence detection


def list_workspace() -> dict:
    root = get_settings().workspace_path
    items = []
    for category in CATEGORIES:
        for folder in (root / category).glob("*"):
            if not folder.is_dir():
                continue
            files = [f for f in folder.iterdir() if f.is_file()]
            items.append(
                {
                    "category": category,
                    "name": folder.name,
                    "path": str(folder),
                    "file_count": len(files),
                    "size_bytes": sum(f.stat().st_size for f in files),
                    "modified": dt.datetime.fromtimestamp(folder.stat().st_mtime).isoformat(),
                }
            )
    items.sort(key=lambda i: i["modified"], reverse=True)
    return {"path": str(root), "exists": root.exists(), "items": items}


class WorkspaceDeleteError(ValueError):
    """The path can't be deleted (outside the workspace, not an item folder, or in use)."""


def item_folder(path: str | Path) -> Path:
    """Resolve `path` to a single item folder (Recordings/0007-title) inside the workspace, or raise.
    Never the workspace root, a category folder, or anything outside them."""
    root = get_settings().workspace_path.resolve()
    p = Path(path).expanduser().resolve()
    if p.parent.parent != root or p.parent.name not in CATEGORIES or not p.is_dir():
        raise WorkspaceDeleteError("Only a file folder inside your Creator Studio folder can be deleted.")
    return p


def delete_item_folder(folder: Path) -> int:
    """Permanently delete one item folder (see `item_folder`). Returns the bytes freed."""
    freed = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    shutil.rmtree(folder)
    return freed


def is_inside(path: str, folder: Path) -> bool:
    return bool(path) and os.path.realpath(path).startswith(str(folder) + os.sep)
