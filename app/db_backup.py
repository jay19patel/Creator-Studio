"""Safe online backup, validation, and import helpers for the local SQLite database."""

from __future__ import annotations

import datetime as dt
import logging
import os
import sqlite3
import tempfile
import threading
import urllib.parse
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.engine.url import make_url

from app.auth.crypto import decrypt
from app.config import get_settings
from app.database import Base, SessionLocal, drop_legacy_columns, engine, ensure_schema_columns
from app.models import BackgroundJob, ContentAsset, YouTubeChannel, YouTubeVideo

logger = logging.getLogger(__name__)

SQLITE_HEADER = b"SQLite format 3\x00"
REQUIRED_TABLES = frozenset({"users", "content_assets", "youtube_channels"})
MAX_IMPORT_BYTES = 250 * 1024 * 1024  # 250 MB safety cap
MAX_BACKUPS_RETAINED = 5
_IMPORT_LOCK = threading.RLock()


class DatabaseBackupError(Exception):
    """Raised when a database backup or import operation cannot be completed safely."""


class DatabaseBusyError(DatabaseBackupError):
    """Raised when a DB import is attempted while background jobs are actively running."""


def _ro_sqlite_uri(path: Path) -> str:
    return f"file:{urllib.parse.quote(str(path.resolve()))}?mode=ro"


def _prune_old_backups(backups_dir: Path, keep: int = MAX_BACKUPS_RETAINED) -> None:
    if not backups_dir.exists():
        return
    files = sorted(
        (p for p in backups_dir.glob("creator_studio-before-import-*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in files[keep:]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            logger.warning("backup_prune_failed", extra={"path": str(stale)}, exc_info=True)


def resolve_sqlite_path(db_url: str | None = None) -> Path:
    """Resolve the filesystem path for a file-backed SQLite database URL."""
    url_str = db_url or get_settings().effective_database_url
    parsed = make_url(url_str)
    if not parsed.drivername.startswith("sqlite"):
        raise DatabaseBackupError("Database download and import are only supported for SQLite databases.")
    if not parsed.database or parsed.database == ":memory:":
        raise DatabaseBackupError("In-memory SQLite databases cannot be exported or imported.")
    return Path(parsed.database).expanduser().resolve()


def _utc_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def create_sqlite_backup(source_path: Path, target_path: Path) -> Path:
    """Create a consistent SQLite backup using SQLite's native online backup API."""
    if not source_path.exists():
        raise DatabaseBackupError(f"Database file not found at {source_path}.")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(_ro_sqlite_uri(source_path), uri=True, timeout=30)
    dst_conn = sqlite3.connect(str(target_path), timeout=30)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return target_path


def export_database_to_temp() -> tuple[Path, str]:
    """Export the live SQLite database to a temporary file and return (path, download_name)."""
    source_path = resolve_sqlite_path()
    tmp_dir = Path(tempfile.mkdtemp(prefix="creator-studio-export-"))
    filename = f"creator-studio-backup-{_utc_stamp()}.db"
    target_path = tmp_dir / filename
    try:
        create_sqlite_backup(source_path, target_path)
    except Exception as exc:
        cleanup_temp_export(target_path)
        if isinstance(exc, DatabaseBackupError):
            raise
        raise DatabaseBackupError("Failed to export the local database.") from exc
    return target_path, filename


def cleanup_temp_export(target_path: Path) -> None:
    """Remove a temporary exported backup file and its parent temp directory."""
    try:
        if target_path.exists():
            target_path.unlink()
        if target_path.parent.exists():
            target_path.parent.rmdir()
    except OSError:
        logger.warning("temp_export_cleanup_failed", extra={"path": str(target_path)}, exc_info=True)


def validate_creator_studio_sqlite(db_path: Path) -> None:
    """Verify that a file is a healthy SQLite DB containing Creator Studio tables."""
    if not db_path.exists() or db_path.stat().st_size < len(SQLITE_HEADER):
        raise DatabaseBackupError("The selected file is empty or not a valid SQLite database.")
    with db_path.open("rb") as fh:
        header = fh.read(len(SQLITE_HEADER))
    if header != SQLITE_HEADER:
        raise DatabaseBackupError("The selected file is not a SQLite database (.db / .sqlite).")

    conn = sqlite3.connect(_ro_sqlite_uri(db_path), uri=True, timeout=15)
    try:
        integrity_row = conn.execute("PRAGMA integrity_check;").fetchone()
        if not integrity_row or str(integrity_row[0]).lower() != "ok":
            raise DatabaseBackupError("The selected SQLite database failed integrity verification.")
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        table_names = {str(r[0]) for r in rows}
    except sqlite3.DatabaseError as exc:
        raise DatabaseBackupError("Could not read the selected SQLite database.") from exc
    finally:
        conn.close()

    missing = sorted(REQUIRED_TABLES - table_names)
    if missing:
        raise DatabaseBackupError(
            f"This database does not look like a Creator Studio backup (missing tables: {', '.join(missing)})."
        )


def _remove_sqlite_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(f"{db_path.name}{suffix}")
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError:
                logger.warning("sqlite_sidecar_remove_failed", extra={"path": str(sidecar)}, exc_info=True)


def _read_counts_and_token_health() -> tuple[dict[str, int], bool]:
    db = SessionLocal()
    try:
        counts = {
            "channels": int(db.execute(select(func.count()).select_from(YouTubeChannel)).scalar_one()),
            "videos": int(db.execute(select(func.count()).select_from(YouTubeVideo)).scalar_one()),
            "assets": int(db.execute(select(func.count()).select_from(ContentAsset)).scalar_one()),
            "jobs": int(db.execute(select(func.count()).select_from(BackgroundJob)).scalar_one()),
        }
        channels = db.execute(select(YouTubeChannel)).scalars().all()
        reconnect_needed = any(
            bool(ch.refresh_token_enc) and not decrypt(ch.refresh_token_enc) for ch in channels
        )
        return counts, reconnect_needed
    finally:
        db.close()


def get_database_info() -> dict[str, Any]:
    """Return metadata and row counts for the current local SQLite database."""
    db_path = resolve_sqlite_path()
    exists = db_path.exists()
    size_bytes = db_path.stat().st_size if exists else 0
    counts, reconnect_needed = _read_counts_and_token_health() if exists else (
        {"channels": 0, "videos": 0, "assets": 0, "jobs": 0},
        False,
    )
    return {
        "path": str(db_path),
        "filename": db_path.name,
        "exists": exists,
        "size_bytes": size_bytes,
        "counts": counts,
        "reconnect_youtube_needed": reconnect_needed,
    }


def import_sqlite_database(upload_path: Path) -> dict[str, Any]:
    """Validate, pause scheduler, back up current data, replace the live SQLite DB, and upgrade schema."""
    validate_creator_studio_sqlite(upload_path)
    from app.scheduler import start_scheduler, stop_scheduler

    with _IMPORT_LOCK:
        live_path = resolve_sqlite_path()
        if live_path.exists():
            check_db = SessionLocal()
            try:
                active_jobs = int(
                    check_db.execute(
                        select(func.count()).select_from(BackgroundJob).where(BackgroundJob.status.in_(("running", "paused")))
                    ).scalar_one()
                )
            except Exception:
                active_jobs = 0
            finally:
                check_db.close()
            if active_jobs > 0:
                raise DatabaseBusyError(
                    f"Wait for {active_jobs} running background job(s) to finish before importing a database."
                )

        stop_scheduler()
        try:
            backup_path_str = ""
            if live_path.exists():
                backups_dir = get_settings().data_path / "backups"
                safety_backup = backups_dir / f"creator_studio-before-import-{_utc_stamp()}.db"
                create_sqlite_backup(live_path, safety_backup)
                backup_path_str = str(safety_backup)
                _prune_old_backups(backups_dir)

            live_path.parent.mkdir(parents=True, exist_ok=True)
            staged_path = live_path.with_name(f".{live_path.name}.import-{_utc_stamp()}.tmp")
            try:
                create_sqlite_backup(upload_path, staged_path)
                engine.dispose()
                _remove_sqlite_sidecars(live_path)
                os.replace(staged_path, live_path)
            except Exception as exc:
                if staged_path.exists():
                    staged_path.unlink(missing_ok=True)
                if isinstance(exc, DatabaseBackupError):
                    raise
                raise DatabaseBackupError("Failed to replace the local database safely.") from exc

            Base.metadata.create_all(bind=engine)
            drop_legacy_columns()
            ensure_schema_columns()

            counts, reconnect_needed = _read_counts_and_token_health()
            logger.info(
                "database_imported",
                extra={"live_path": str(live_path), "backup_path": backup_path_str, "reconnect_needed": reconnect_needed},
            )
            return {
                "ok": True,
                "backup_path": backup_path_str,
                "counts": counts,
                "reconnect_youtube_needed": reconnect_needed,
                "database": get_database_info(),
            }
        finally:
            start_scheduler()
