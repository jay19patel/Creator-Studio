"""Shared time-range filtering helpers for local-DB analytics views."""

from __future__ import annotations

import datetime as dt

RANGE_OPTIONS: list[tuple[str, str]] = [
    ("all", "All time"),
    ("1y", "1 Year"),
    ("6m", "6 Months"),
    ("1m", "1 Month"),
    ("1w", "1 Week"),
    ("today", "Today"),
]

_RANGE_LABELS: dict[str, str] = dict(RANGE_OPTIONS)

_RANGE_DAYS: dict[str, int] = {
    "1y": 365,
    "6m": 180,
    "1m": 30,
    "1w": 7,
}


def normalize_range(range_key: str | None) -> str:
    """Return a supported range key, defaulting unknown values to 'all'."""
    cleaned = (range_key or "all").strip().lower()
    return cleaned if cleaned in _RANGE_LABELS else "all"


def range_label(range_key: str) -> str:
    """Return the human-readable label for a range key."""
    return _RANGE_LABELS.get(normalize_range(range_key), "All time")


def range_options_payload() -> list[dict[str, str]]:
    """Serialize supported range options for API responses."""
    return [{"key": key, "label": label} for key, label in RANGE_OPTIONS]


def as_utc(value: dt.datetime | None) -> dt.datetime | None:
    """Normalize naive SQLite timestamps to timezone-aware UTC datetimes."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def local_date(value: dt.datetime) -> dt.date:
    """Calendar day on this computer. The sidecar runs on the user's machine, so its time zone is theirs."""
    return as_utc(value).astimezone().date()


def get_range_cutoff(range_key: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """Return the inclusive UTC cutoff datetime for a range key, or None for 'all'."""
    key = normalize_range(range_key)
    if key == "all":
        return None
    ref = as_utc(now) or dt.datetime.now(dt.timezone.utc)
    if key == "today":
        return ref.replace(hour=0, minute=0, second=0, microsecond=0)
    return ref - dt.timedelta(days=_RANGE_DAYS[key])


def is_in_range(timestamp: dt.datetime | None, cutoff: dt.datetime | None) -> bool:
    """Return True if a timestamp satisfies the active cutoff filter."""
    if cutoff is None:
        return True
    normalized = as_utc(timestamp)
    if normalized is None:
        return False
    return normalized >= cutoff
