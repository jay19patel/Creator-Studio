from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

settings = get_settings()
db_url = settings.effective_database_url
_connect_args = {"check_same_thread": False, "timeout": 30} if db_url.startswith("sqlite") else {}
engine = create_engine(db_url, connect_args=_connect_args)

if db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _configure_sqlite_pragmas(dbapi_conn, _conn_record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=30000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Google Drive was removed; old databases still carry its NOT NULL columns, which would break inserts.
_LEGACY_COLUMNS = {
    "users": ["drive_access_token_enc", "drive_refresh_token_enc", "drive_token_expiry", "drive_folder_id"],
    "content_assets": ["drive_file_id"],
}


_ADDED_COLUMNS = {
    "content_assets": [
        ("scheduled_for", "DATETIME"),
        ("upload_status", "VARCHAR(32) NOT NULL DEFAULT 'not_scheduled'"),
        ("schedule_mode", "VARCHAR(32) NOT NULL DEFAULT 'local'"),
        ("youtube_video_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("uploaded_at", "DATETIME"),
        ("thumbnail_path", "VARCHAR(1000) NOT NULL DEFAULT ''"),
        ("youtube_description", "TEXT NOT NULL DEFAULT ''"),
        ("youtube_tags", "TEXT NOT NULL DEFAULT ''"),
        ("youtube_visibility", "VARCHAR(24) NOT NULL DEFAULT 'private'"),
        ("approved_at", "DATETIME"),
        ("approved_by", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("scene_media", "TEXT NOT NULL DEFAULT ''"),
        ("target_channel", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("clip", "TEXT NOT NULL DEFAULT ''"),
    ],
    "channel_strategies": [
        ("ideas_refreshed_at", "DATETIME"),
        ("niches", "TEXT NOT NULL DEFAULT '[]'"),
        ("news_feeds", "TEXT NOT NULL DEFAULT '[]'"),
    ],
    "youtube_channels": [
        ("thumbnail_url", "VARCHAR(500) NOT NULL DEFAULT ''"),
        ("last_synced_at", "DATETIME"),
        ("handle", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("description", "TEXT NOT NULL DEFAULT ''"),
        ("keywords", "TEXT NOT NULL DEFAULT ''"),
        ("banner_url", "VARCHAR(1000) NOT NULL DEFAULT ''"),
        ("default_language", "VARCHAR(32) NOT NULL DEFAULT ''"),
        ("country", "VARCHAR(16) NOT NULL DEFAULT ''"),
        ("subscriber_count", "INTEGER NOT NULL DEFAULT 0"),
        ("channel_view_count", "INTEGER NOT NULL DEFAULT 0"),
        ("channel_video_count", "INTEGER NOT NULL DEFAULT 0"),
        ("sections_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("profile_synced_at", "DATETIME"),
        ("banner_rotation_days", "INTEGER NOT NULL DEFAULT 0"),
        ("banner_theme_index", "INTEGER NOT NULL DEFAULT 0"),
        ("banner_tagline", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("focus_topics", "TEXT NOT NULL DEFAULT ''"),
        ("banner_last_updated_at", "DATETIME"),
        ("banner_style", "TEXT NOT NULL DEFAULT ''"),
        ("signin_expired", "BOOLEAN NOT NULL DEFAULT 0"),
    ],
}


def ensure_schema_columns() -> None:
    """Add columns introduced after the initial SQLite schema existed."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    for table, col_defs in _ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for col_name, col_sql in col_defs:
            if col_name in existing:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_sql}"))


def drop_legacy_columns() -> None:
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    for table, cols in _LEGACY_COLUMNS.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for col in (c for c in cols if c in existing):
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {col}"))
