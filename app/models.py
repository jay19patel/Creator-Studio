"""All persistence models for the Creator Studio app, kept in one file while the
schema is still taking shape. Split by domain once it grows past this.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Date, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class User(Base):
    """A Studio user, authenticated only via 'Sign in with Google' — no passwords."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    google_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    picture_url: Mapped[str] = mapped_column(String(500), default="")

    # Encrypted (Fernet) Google OAuth tokens, scoped to Drive access. See app/auth/crypto.py.
    drive_access_token_enc: Mapped[str] = mapped_column(Text, default="")
    drive_refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    drive_token_expiry: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    drive_folder_id: Mapped[str] = mapped_column(String(128), default="")  # app's root folder in their Drive

    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    assets: Mapped[list["ContentAsset"]] = relationship(back_populates="owner")
    channels: Mapped[list["YouTubeChannel"]] = relationship(back_populates="owner")


class ContentAsset(Base):
    """One piece of content moving through a creation pipeline (short, long video,
    or PDF/thumbnail pack). `kind` and `source_type` select which Celery
    task in app/tasks.py processes it.
    """

    __tablename__ = "content_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    title: Mapped[str] = mapped_column(String(255), default="Untitled")
    kind: Mapped[str] = mapped_column(String(32))
    # short | long | pdf

    source_type: Mapped[str] = mapped_column(String(32))
    # youtube_url_clip | youtube_url_regenerate | script | video_to_script |
    # news_short | facecam_recording

    source_url: Mapped[str] = mapped_column(String(1000), default="")
    script_text: Mapped[str] = mapped_column(Text, default="")
    style: Mapped[str] = mapped_column(String(64), default="")
    # for script_text videos: tutorial | sci_fi | explainer | ... (see app/styles.py)
    target_output: Mapped[str] = mapped_column(String(16), default="")
    # ai_video | facecam — only meaningful while source_type == video_to_script;
    # read once script extraction is real, to know what to build next. See
    # app/tasks.py::task_extract_script_from_video.

    status: Mapped[str] = mapped_column(String(32), default="queued")
    # queued | processing | needs_implementation | done | failed
    error: Mapped[str] = mapped_column(Text, default="")

    output_path: Mapped[str] = mapped_column(String(1000), default="")  # local render output, pre-upload
    drive_file_id: Mapped[str] = mapped_column(String(128), default="")  # where it landed in Drive

    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    owner: Mapped[User] = relationship(back_populates="assets")
    copyright_check: Mapped["CopyrightCheck | None"] = relationship(
        back_populates="asset", uselist=False, cascade="all, delete-orphan"
    )


class NewsIdea(Base):
    """A content idea worth turning into a short — either found automatically
    (task_research_daily_news, for source_kind='news') or added by hand.
    Shorts-only by design: long-form isn't in scope for this section.
    """

    __tablename__ = "news_ideas"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    title: Mapped[str] = mapped_column(String(255))
    summary: Mapped[str] = mapped_column(Text, default="")
    source_url: Mapped[str] = mapped_column(String(1000), default="")
    category: Mapped[str] = mapped_column(String(32), default="tech")
    # tech | ai | leak | update — only meaningful when source_kind == "news"

    source_kind: Mapped[str] = mapped_column(String(32), default="news")
    # news | youtube_trend | reference_video | own_idea — the 4 source types
    # on the /sources page; news rows come from task_research_daily_news or a
    # manual add, the other 3 are always added by hand

    status: Mapped[str] = mapped_column(String(32), default="new")
    # new | used

    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class YouTubeChannel(Base):
    """A YouTube channel connected for upload/analytics/management.

    Separate OAuth grant from Drive login: connecting a channel asks for extra
    `youtube` scopes on top of the base sign-in, so a user can log in without
    ever granting channel-management access.
    """

    __tablename__ = "youtube_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    channel_id: Mapped[str] = mapped_column(String(64), unique=True)
    channel_title: Mapped[str] = mapped_column(String(255), default="")

    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    token_expiry: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    connected_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    owner: Mapped[User] = relationship(back_populates="channels")
    videos: Mapped[list["YouTubeVideo"]] = relationship(back_populates="channel", cascade="all, delete-orphan")


class YouTubeVideo(Base):
    """One video on a connected channel, with the stats the Data API actually
    exposes. Synced by app/tasks.py::task_sync_youtube_channel via
    app/youtube/service.py.

    Note: YouTube removed public dislike counts in Dec 2021, and the Data API
    no longer returns a dislikeCount field to anyone, owner included — so
    there's no dislike_count column here. See README's API reference section.
    """

    __tablename__ = "youtube_videos"
    __table_args__ = (UniqueConstraint("channel_id", "video_id", name="uq_channel_video"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("youtube_channels.id", ondelete="CASCADE"), index=True)

    video_id: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    thumbnail_url: Mapped[str] = mapped_column(String(500), default="")
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int] = mapped_column(default=0)

    view_count: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(default=0)
    comment_count: Mapped[int] = mapped_column(default=0)

    content_tag: Mapped[str] = mapped_column(String(32), default="")
    # funny | tutorial | trading | vlog | educational | other — set by hand on
    # /channel for now; see app/tasks.py for the auto-tagging TODO. Used to
    # answer "which kind of video gets the most response on our channel".

    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    channel: Mapped["YouTubeChannel"] = relationship(back_populates="videos")
    comments: Mapped[list["VideoComment"]] = relationship(back_populates="video", cascade="all, delete-orphan")
    snapshots: Mapped[list["VideoStatsSnapshot"]] = relationship(
        back_populates="video", cascade="all, delete-orphan", order_by="VideoStatsSnapshot.snapshot_date"
    )


class VideoComment(Base):
    """A top comment pulled from a video, so reaction can be read (not just
    counted). Synced alongside stats by task_sync_youtube_channel.
    """

    __tablename__ = "video_comments"
    __table_args__ = (UniqueConstraint("video_id", "comment_id", name="uq_video_comment"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("youtube_videos.id", ondelete="CASCADE"), index=True)

    comment_id: Mapped[str] = mapped_column(String(64))
    author: Mapped[str] = mapped_column(String(255), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    like_count: Mapped[int] = mapped_column(default=0)
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    video: Mapped["YouTubeVideo"] = relationship(back_populates="comments")


class VideoStatsSnapshot(Base):
    """One day's view/like/comment count for a video. Kept daily (instead of
    overwriting YouTubeVideo's totals in place) so "what's its reaction doing"
    is a trend, not just a single current number.
    """

    __tablename__ = "video_stats_snapshots"
    __table_args__ = (UniqueConstraint("video_id", "snapshot_date", name="uq_video_snapshot_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("youtube_videos.id", ondelete="CASCADE"), index=True)

    snapshot_date: Mapped[dt.date] = mapped_column(Date)
    view_count: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(default=0)
    comment_count: Mapped[int] = mapped_column(default=0)

    captured_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    video: Mapped["YouTubeVideo"] = relationship(back_populates="snapshots")


class CopyrightCheck(Base):
    """Result of a copyright/content-ID style check run against a ContentAsset.

    See app/tasks.py::task_check_copyright for what is and isn't implemented yet.
    """

    __tablename__ = "copyright_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("content_assets.id", ondelete="CASCADE"), unique=True, index=True
    )

    status: Mapped[str] = mapped_column(String(32), default="pending")
    # pending | needs_implementation | clear | flagged
    details: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    asset: Mapped[ContentAsset] = relationship(back_populates="copyright_check")


class BackgroundJob(Base):
    """One Celery task run, logged for the /jobs page. Celery itself doesn't
    keep history without extra infra (Flower, a result-backend query layer) —
    this is the simple, DB-backed alternative: every task in app/tasks.py logs
    itself via app/jobs.py::track_job.
    """

    __tablename__ = "background_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_name: Mapped[str] = mapped_column(String(100))
    related_kind: Mapped[str] = mapped_column(String(32), default="")
    # content_asset | youtube_channel | news_research
    related_id: Mapped[int | None] = mapped_column(nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="running")
    # running | succeeded | failed | needs_implementation
    error: Mapped[str] = mapped_column(Text, default="")

    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
