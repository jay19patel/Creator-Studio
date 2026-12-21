from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

settings = get_settings()
db_url = settings.effective_database_url
_connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
engine = create_engine(db_url, connect_args=_connect_args)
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
    "youtube_channels": [
        ("thumbnail_url", "VARCHAR(500) NOT NULL DEFAULT ''"),
        ("last_synced_at", "DATETIME"),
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
