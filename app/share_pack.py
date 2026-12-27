"""Share packs: a .zip of chosen Asset library files and scripts/videos that another person can import.

Not a backup (app/db_backup.py replaces the whole database): importing a pack only ever adds rows and files.
The zip comes from someone else, so import reads only the members its manifest names, checks every name and
size from the zip's index before reading any data, and lets store_upload enforce each kind's file types.
Nothing from the zip is ever extracted by its own name or executed.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import shutil
import tempfile
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from sqlalchemy.orm import Session

from app import asset_library
from app.config import get_settings
from app.db_backup import cleanup_temp_export
from app.media_store import asset_dir
from app.models import ContentAsset, MediaAsset

FORMAT = "creator-studio-share-pack"
VERSION = 1
MAX_PACK_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB: the upload, and everything in it once unpacked
MAX_MANIFEST_BYTES = 5 * 1024 * 1024
PENDING_TTL_S = 3600
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm")
THUMB_EXTS = (".jpg", ".jpeg", ".png", ".webp")
CONTENT_KINDS = ("short", "long", "pdf")
SOURCE_TYPES = ("youtube_url_clip", "youtube_url_regenerate", "script", "video_to_script", "news_short", "facecam_recording")
VISIBILITIES = ("private", "unlisted", "public")
SCRIPT_FIELDS = ("title", "kind", "source_type", "source_url", "style", "script_text",
                 "youtube_description", "youtube_tags", "youtube_visibility")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,64}")
_CHUNK = 1024 * 1024
_READ_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, OSError)


class SharePackError(ValueError):
    """Not a valid share pack, unsafe contents, or an expired import."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "item"


def _text(d: dict, key: str, limit: int = 1_000_000) -> str:
    val = d.get(key)
    return val.strip()[:limit] if isinstance(val, str) else ""


def _media_file(path: str, exts: tuple[str, ...]) -> Path | None:
    p = Path(path or "")
    return p if path and p.suffix.lower() in exts and p.is_file() else None


def _media_bytes(s: ContentAsset) -> int:
    return sum(p.stat().st_size for p in (_media_file(s.output_path, VIDEO_EXTS), _media_file(s.thumbnail_path, THUMB_EXTS)) if p)


# ---------------------------------------------------------------- export

def export_choices(db: Session, owner_id: int) -> dict:
    """Everything the owner can put in a pack, for the export checklist."""
    assets = db.query(MediaAsset).filter(MediaAsset.owner_id == owner_id).order_by(MediaAsset.kind, MediaAsset.title).all()
    scripts = db.query(ContentAsset).filter(ContentAsset.owner_id == owner_id).order_by(ContentAsset.created_at.desc()).all()
    return {
        "kinds": asset_library.KINDS,
        "max_bytes": MAX_PACK_BYTES,
        "assets": [asset_library.asset_to_dict(a) for a in assets],
        "scripts": [{"id": s.id, "title": s.title, "kind": s.kind, "status": s.status, "media_bytes": _media_bytes(s)} for s in scripts],
    }


def _add_media(zf: zipfile.ZipFile, path: str, exts: tuple[str, ...], stem: str, title: str) -> str | None:
    src = _media_file(path, exts)
    if src is None:
        return None
    if src.stat().st_size > asset_library.MAX_UPLOAD_BYTES:
        raise SharePackError(f"The video of '{title}' is larger than 1 GB. Untick its files or leave it out.")
    name = f"{stem}{src.suffix.lower()}"
    zf.write(src, name)
    return name


def export_pack(db: Session, owner_id: int, asset_ids: list[int], script_ids: list[int], include_media: bool) -> tuple[Path, str]:
    """Zip the chosen library files and scripts (only the owner's) to a temp file. Returns (path, download_name)."""
    assets = db.query(MediaAsset).filter(MediaAsset.owner_id == owner_id, MediaAsset.id.in_(asset_ids)).order_by(MediaAsset.id).all()
    scripts = db.query(ContentAsset).filter(ContentAsset.owner_id == owner_id, ContentAsset.id.in_(script_ids)).order_by(ContentAsset.id).all()
    filename = f"creator-studio-pack-{dt.datetime.now():%Y%m%d-%H%M}.zip"
    target = Path(tempfile.mkdtemp(prefix="creator-studio-pack-")) / filename
    manifest = {"format": FORMAT, "version": VERSION, "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "assets": [], "scripts": []}
    try:
        # Stored, not deflated: music, video and images are already compressed.
        with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as zf:
            for i, a in enumerate(assets, 1):
                src = Path(a.file_path)
                if not src.is_file():
                    continue
                name = f"assets/{a.kind}/{i:03d}-{_slug(a.title)}{src.suffix.lower()}"
                zf.write(src, name)
                manifest["assets"].append({"kind": a.kind, "title": a.title, "tags": a.tags, "rights_confirmed": a.rights_confirmed,
                                           "duration_s": a.duration_s, "file": name})
            for i, s in enumerate(scripts, 1):
                entry = {k: getattr(s, k) or "" for k in SCRIPT_FIELDS}
                stem = f"videos/{i:03d}-{_slug(s.title)}/"
                entry["video"] = _add_media(zf, s.output_path, VIDEO_EXTS, stem + "video", s.title) if include_media else None
                entry["thumbnail"] = _add_media(zf, s.thumbnail_path, THUMB_EXTS, stem + "thumbnail", s.title) if include_media else None
                manifest["scripts"].append(entry)
            if sum(info.file_size for info in zf.infolist()) > MAX_PACK_BYTES:
                raise SharePackError("This pack would be larger than 4 GB. Pick fewer items, or leave out video files.")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2), compress_type=zipfile.ZIP_DEFLATED)
    except BaseException:
        cleanup_temp_export(target)
        raise
    return target, filename


# ---------------------------------------------------------------- import

def _pending_dir() -> Path:
    folder = get_settings().data_path / "share-packs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def discard(token: str) -> None:
    """Delete an uploaded pack that is waiting to be imported."""
    if _TOKEN.fullmatch(token or ""):
        (_pending_dir() / f"{token}.zip").unlink(missing_ok=True)


def _save_upload(stream: BinaryIO) -> str:
    """Store an uploaded pack under the app data dir and return its token. Replaces any unfinished earlier upload."""
    for old in _pending_dir().glob("*.zip"):
        old.unlink(missing_ok=True)
    token = secrets.token_urlsafe(18)
    target = _pending_dir() / f"{token}.zip"
    written = 0
    try:
        with target.open("wb") as out:
            while chunk := stream.read(_CHUNK):
                written += len(chunk)
                if written > MAX_PACK_BYTES:
                    raise SharePackError("This pack is larger than the 4 GB limit.")
                out.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return token


def _open(token: str) -> zipfile.ZipFile:
    path = _pending_dir() / f"{token}.zip"
    if not _TOKEN.fullmatch(token or "") or not path.is_file():
        raise SharePackError("This import has expired. Choose the pack again.")
    if time.time() - path.stat().st_mtime > PENDING_TTL_S:
        path.unlink(missing_ok=True)
        raise SharePackError("This import has expired. Choose the pack again.")
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SharePackError("This file is not a .zip share pack.") from exc


def _member(zf: zipfile.ZipFile, name, prefix: str, exts: tuple[str, ...] | None = None) -> zipfile.ZipInfo:
    """The zip entry the manifest names, if it is a safe relative path under `prefix`, readable, and within 1 GB."""
    if (not isinstance(name, str) or not name.startswith(prefix) or "\\" in name or ":" in name
            or ".." in PurePosixPath(name).parts or (exts and PurePosixPath(name).suffix.lower() not in exts)):
        raise SharePackError(f"The pack lists an unsafe file name: {str(name)[:120]!r}.")
    try:
        info = zf.getinfo(name)
    except KeyError:
        raise SharePackError(f"The pack is missing {name[:120]}.") from None
    if info.is_dir() or info.flag_bits & 0x1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise SharePackError(f"{name[:120]} in the pack can't be read (encrypted or unsupported).")
    if info.file_size > asset_library.MAX_UPLOAD_BYTES:
        raise SharePackError(f"{name[:120]} in the pack is larger than the 1 GB limit.")
    return info


def _read_manifest(zf: zipfile.ZipFile) -> dict:
    """Validate the manifest and every file it names, from the zip's index only (no member data is read)."""
    try:
        info = zf.getinfo("manifest.json")
    except KeyError:
        raise SharePackError("This zip is not a Creator Studio share pack (no manifest.json).") from None
    if info.file_size > MAX_MANIFEST_BYTES:
        raise SharePackError("The pack's manifest is too large.")
    try:
        m = json.loads(zf.read(info))
    except (ValueError, *_READ_ERRORS) as exc:
        raise SharePackError("The pack's manifest is damaged.") from exc
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise SharePackError("This zip is not a Creator Studio share pack.")
    if m.get("version") != VERSION:
        raise SharePackError(f"This pack uses format version {str(m.get('version'))[:10]}; this app reads version {VERSION}. Update Creator Studio.")
    assets, scripts = m.get("assets"), m.get("scripts")
    if not isinstance(assets, list) or not isinstance(scripts, list) or not all(isinstance(x, dict) for x in assets + scripts):
        raise SharePackError("The pack's manifest is damaged.")
    total = 0
    for a in assets:
        if a.get("kind") not in asset_library.KINDS:
            raise SharePackError(f"The pack has an unknown asset type: {str(a.get('kind'))[:40]!r}.")
        total += _member(zf, a.get("file"), f"assets/{a['kind']}/").file_size
    for s in scripts:
        for key, exts in (("video", VIDEO_EXTS), ("thumbnail", THUMB_EXTS)):
            if s.get(key) is not None:
                total += _member(zf, s[key], "videos/", exts).file_size
    if total > MAX_PACK_BYTES:
        raise SharePackError("The pack unpacks to more than the 4 GB limit.")
    return m


def _asset_title(a: dict) -> str:
    # Same title store_upload will give it, so duplicates are found by what the library will hold.
    return (_text(a, "title") or PurePosixPath(a["file"]).stem)[:255]


def inspect_pack(db: Session, owner_id: int, token: str) -> dict:
    """What a pending pack holds, for the import checklist. Assets with the same kind, title and size as one
    already in the library are marked `duplicate`."""
    with _open(token) as zf:
        m = _read_manifest(zf)
        have = {(a.kind, a.title, a.size_bytes) for a in db.query(MediaAsset).filter(MediaAsset.owner_id == owner_id)}
        assets = []
        for i, a in enumerate(m["assets"]):
            size, title = zf.getinfo(a["file"]).file_size, _asset_title(a)
            assets.append({"index": i, "kind": a["kind"], "title": title, "tags": _text(a, "tags", 2000),
                           "size_bytes": size, "duplicate": (a["kind"], title, size) in have})
        scripts = [{
            "index": i, "title": _text(s, "title", 255) or "Untitled", "kind": _text(s, "kind", 32),
            "has_video": bool(s.get("video")), "has_thumbnail": bool(s.get("thumbnail")),
            "size_bytes": sum(zf.getinfo(s[k]).file_size for k in ("video", "thumbnail") if s.get(k)),
        } for i, s in enumerate(m["scripts"])]
    return {"token": token, "created_at": _text(m, "created_at", 40), "app_version": _text(m, "app_version", 40),
            "kinds": asset_library.KINDS, "assets": assets, "scripts": scripts}


def inspect_upload(db: Session, owner_id: int, stream: BinaryIO) -> dict:
    """Store an uploaded pack, validate it, and return its checklist + token. An invalid pack is deleted at once."""
    token = _save_upload(stream)
    try:
        return inspect_pack(db, owner_id, token)
    except BaseException:
        discard(token)
        raise


def _import_script(db: Session, owner_id: int, zf: zipfile.ZipFile, s: dict) -> None:
    kind = s.get("kind") if s.get("kind") in CONTENT_KINDS else "short"
    asset = ContentAsset(
        owner_id=owner_id, title=_text(s, "title", 255) or "Imported script", kind=kind,
        source_type=s.get("source_type") if s.get("source_type") in SOURCE_TYPES else "script",
        source_url=_text(s, "source_url", 1000), script_text=_text(s, "script_text"), style=_text(s, "style", 64),
        youtube_description=_text(s, "youtube_description"), youtube_tags=_text(s, "youtube_tags"),
        youtube_visibility=s.get("youtube_visibility") if s.get("youtube_visibility") in VISIBILITIES else "private",
        status="draft",
    )
    db.add(asset)
    db.commit()  # the id names its workspace folder
    files = [(key, s[key]) for key in ("video", "thumbnail") if s.get(key)]
    if not files:
        return
    folder = asset_dir(asset.id, asset.title, "Shorts" if kind == "short" else "Videos")
    written: list[Path] = []
    try:
        for key, name in files:
            target = folder / f"{key}{PurePosixPath(name).suffix.lower()}"
            with zf.open(name) as src, target.open("wb") as out:
                written.append(target)
                shutil.copyfileobj(src, out, _CHUNK)
            if key == "video":
                asset.output_path, asset.status = str(target), "done"
            else:
                asset.thumbnail_path = str(target)
        db.commit()
    except BaseException:
        for p in written:
            p.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()
        db.delete(asset)
        db.commit()
        raise


def _read_error(exc: Exception) -> str:
    return f"Could not save it: {exc}" if isinstance(exc, OSError) else "Its file in the pack is damaged."


def import_pack(db: Session, owner_id: int, token: str, asset_indexes: list[int], script_indexes: list[int]) -> dict:
    """Add the chosen pack items to the owner's library and content list (never replaces or deletes anything),
    then delete the pending pack. Returns counts and the skipped items with reasons."""
    imported = {"assets": 0, "scripts": 0}
    skipped: list[dict] = []
    try:
        with _open(token) as zf:
            m = _read_manifest(zf)
            for i in sorted({i for i in asset_indexes if 0 <= i < len(m["assets"])}):
                a = m["assets"][i]
                try:
                    with zf.open(a["file"]) as stream:
                        asset = asset_library.store_upload(db, owner_id, kind=a["kind"], filename=PurePosixPath(a["file"]).name,
                                                           stream=stream, title=_asset_title(a), tags=_text(a, "tags", 2000))
                    imported["assets"] += 1  # rights stay unconfirmed: the licence is the importer's to confirm
                except asset_library.AssetUploadError as exc:
                    skipped.append({"title": _asset_title(a), "reason": str(exc)})
                except _READ_ERRORS as exc:
                    skipped.append({"title": _asset_title(a), "reason": _read_error(exc)})
            for i in sorted({i for i in script_indexes if 0 <= i < len(m["scripts"])}):
                s = m["scripts"][i]
                try:
                    _import_script(db, owner_id, zf, s)
                    imported["scripts"] += 1
                except _READ_ERRORS as exc:
                    skipped.append({"title": _text(s, "title", 255) or "Untitled", "reason": _read_error(exc)})
    finally:
        discard(token)
    return {"imported": imported, "skipped": skipped}
