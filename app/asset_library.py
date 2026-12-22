"""The Asset library ("asset book"): the user's own music, B-roll, images, face clips, logos and
sound effects, stored under <workspace>/Assets/<kind>/.

Video creation picks from here instead of a fixed bundled file. The picker prefers files whose tags
match the script line, then the least recently used one, so consecutive videos rotate through the
library instead of reusing the same track or clip every time.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import MediaAsset

KINDS: dict[str, str] = {
    "music": "Background music",
    "broll": "B-roll video",
    "image": "Image / screenshot",
    "face": "Face / talking clip",
    "logo": "Logo",
    "sfx": "Sound effect",
    "font": "Font",
}
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "music": (".mp3", ".wav", ".m4a", ".aac", ".ogg"),
    "sfx": (".mp3", ".wav", ".m4a", ".aac", ".ogg"),
    "broll": (".mp4", ".mov", ".m4v", ".webm"),
    "face": (".mp4", ".mov", ".m4v", ".webm"),
    "image": (".jpg", ".jpeg", ".png", ".webp"),
    "logo": (".png", ".jpg", ".jpeg", ".webp"),
    "font": (".ttf", ".otf"),
}
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB
_CHUNK = 1024 * 1024
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


class AssetUploadError(ValueError):
    """Wrong file type, empty file, or over the size limit."""


def library_dir(kind: str) -> Path:
    folder = get_settings().workspace_path / "Assets" / kind
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def tag_list(raw: str) -> list[str]:
    return [t.strip().lower() for t in re.split(r"[,\n]+", raw or "") if t.strip()]


def store_upload(db: Session, owner_id: int, *, kind: str, filename: str, stream: BinaryIO, title: str = "", tags: str = "") -> MediaAsset:
    """Stream an uploaded file into the library and record it. Raises AssetUploadError."""
    if kind not in KINDS:
        raise AssetUploadError(f"Unknown asset type '{kind}'.")
    ext = Path(filename or "").suffix.lower()
    if ext not in EXTENSIONS[kind]:
        raise AssetUploadError(f"{KINDS[kind]} must be one of: {', '.join(EXTENSIONS[kind])}.")
    stem = re.sub(r"[^a-z0-9]+", "-", Path(filename).stem.lower()).strip("-")[:50] or kind
    folder = library_dir(kind)
    target = folder / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{stem}{ext}"
    tmp = target.with_name("." + target.name + ".part")
    written = 0
    try:
        with tmp.open("wb") as out:
            while chunk := stream.read(_CHUNK):
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    raise AssetUploadError("File is larger than the 1 GB limit.")
                out.write(chunk)
        if written == 0:
            raise AssetUploadError("The file is empty.")
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if kind == "font":
        try:
            from PIL import ImageFont

            ImageFont.truetype(str(target), 20)
        except OSError as exc:
            target.unlink(missing_ok=True)
            raise AssetUploadError("This font file can't be read. Use a .ttf or .otf font.") from exc
    duration = 0.0
    if kind in ("music", "sfx", "broll", "face"):
        from app.studio_engine.renderer import probe_duration_seconds

        duration = round(probe_duration_seconds(target), 2)
    asset = MediaAsset(
        owner_id=owner_id, kind=kind, title=(title.strip() or Path(filename).stem)[:255],
        tags=", ".join(tag_list(tags)), file_path=str(target), size_bytes=written, duration_s=duration,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset


def match_score(tags: str, text: str) -> int:
    """How many of the asset's tags (or their words) appear in the text."""
    words = {w.lower() for w in _WORD.findall(text or "")}
    hay = (text or "").lower()
    score = 0
    for tag in tag_list(tags):
        if " " in tag and tag in hay:
            score += 2
        elif tag in words:
            score += 1
    return score


def candidates(db: Session, owner_id: int, kind: str) -> list[MediaAsset]:
    rows = db.query(MediaAsset).filter(MediaAsset.owner_id == owner_id, MediaAsset.kind == kind).all()
    return [a for a in rows if Path(a.file_path).is_file()]


def pick(db: Session, owner_id: int, kind: str, text: str = "", *, require_match: bool = False,
         exclude: set[int] | None = None) -> MediaAsset | None:
    """Best-matching file of `kind`, rotating: tag matches first, then least used, then oldest use."""
    pool = [a for a in candidates(db, owner_id, kind) if a.id not in (exclude or set())]
    scored = [(match_score(a.tags, text), a) for a in pool]
    if require_match:
        scored = [(s, a) for s, a in scored if s > 0]
    if not scored:
        return None
    never = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    scored.sort(key=lambda sa: (-sa[0], sa[1].use_count, (sa[1].last_used_at or never).replace(tzinfo=dt.timezone.utc), sa[1].id))
    return scored[0][1]


def mark_used(db: Session, assets: list[MediaAsset]) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    for a in assets:
        a.use_count += 1
        a.last_used_at = now
    db.commit()


def asset_to_dict(a: MediaAsset) -> dict:
    return {
        "id": a.id,
        "kind": a.kind,
        "kind_label": KINDS.get(a.kind, a.kind),
        "title": a.title,
        "tags": a.tags,
        "file_path": a.file_path,
        "file_exists": Path(a.file_path).is_file(),
        "size_bytes": a.size_bytes,
        "duration_s": a.duration_s,
        "rights_confirmed": a.rights_confirmed,
        "use_count": a.use_count,
        "last_used_at": a.last_used_at.isoformat() if a.last_used_at else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }
