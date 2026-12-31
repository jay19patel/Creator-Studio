"""All persistence models for the Creator Studio app, kept in one file while the
schema is still taking shape. Split by domain once it grows past this.
"""

from __future__ import annotations

import datetime as dt
import enum

from sqlalchemy import Date, DateTime, Enum, ForeignKey, String, Text, TypeDecorator, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class UTCDateTime(TypeDecorator):
    """SQLite drops the time zone. Without it the API sends "2026-12-23T06:37", which the page reads as local
    time: every hour shown is wrong, and editing a schedule moves it. So store UTC and always load as UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(dt.timezone.utc) if value is not None and value.tzinfo else value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=dt.timezone.utc) if value is not None and value.tzinfo is None else value


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class User(Base):
    """The local desktop user. No login: everything stays on this Mac."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    google_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    picture_url: Mapped[str] = mapped_column(String(500), default="")

    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

    assets: Mapped[list["ContentAsset"]] = relationship(back_populates="owner")
    channels: Mapped[list["YouTubeChannel"]] = relationship(back_populates="owner")


class ContentAsset(Base):
    """One piece of content moving through a creation pipeline (short, long video,
    or PDF/thumbnail pack). `kind` and `source_type` select which background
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

    output_path: Mapped[str] = mapped_column(String(1000), default="")  # file inside the local workspace folder
    thumbnail_path: Mapped[str] = mapped_column(String(1000), default="")
    youtube_description: Mapped[str] = mapped_column(Text, default="")
    youtube_tags: Mapped[str] = mapped_column(Text, default="")
    youtube_visibility: Mapped[str] = mapped_column(String(24), default="private")
    # private | unlisted | public

    scheduled_for: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    upload_status: Mapped[str] = mapped_column(String(32), default="not_scheduled")
    # not_scheduled | scheduled | uploaded | failed
    schedule_mode: Mapped[str] = mapped_column(String(32), default="local")
    # local | youtube
    youtube_video_id: Mapped[str] = mapped_column(String(64), default="")
    target_channel: Mapped[str] = mapped_column(String(64), default="")
    # YouTube id ("UC...") of the channel to publish on; empty = the first connected one. See app/channels.py.
    clip: Mapped[str] = mapped_column(Text, default="")
    # JSON of a clip cut from a longer video: {"mode": topics | duration | chapters, "file": local path or "",
    # "seconds", "count"}, plus "spans" once chosen. See app/studio_engine/topic_clips.py.
    uploaded_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    # Human approval gate: the pipeline's Publish stage refuses any asset where this is unset.
    approved_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    approved_by: Mapped[str] = mapped_column(String(255), default="")

    # {"script_hash": ..., "scenes": [{"text", "need", "hint", "asset_id"}]}: what each line of the script
    # should show (B-roll / image / face clip) and which Asset library item fills it. See app/studio_engine/scene_plan.py.
    scene_media: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow, onupdate=_utcnow)

    owner: Mapped[User] = relationship(back_populates="assets")
    copyright_check: Mapped["CopyrightCheck | None"] = relationship(
        back_populates="asset", uselist=False, cascade="all, delete-orphan"
    )


class YouTubeChannel(Base):
    """A YouTube channel connected for upload/analytics/management.

    Optional Google OAuth grant with `youtube` scopes (needs the user's own
    Google Client ID/Secret from Settings).
    """

    __tablename__ = "youtube_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    channel_id: Mapped[str] = mapped_column(String(64), unique=True)
    channel_title: Mapped[str] = mapped_column(String(255), default="")
    thumbnail_url: Mapped[str] = mapped_column(String(500), default="")
    handle: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    keywords: Mapped[str] = mapped_column(Text, default="")
    banner_url: Mapped[str] = mapped_column(String(1000), default="")
    default_language: Mapped[str] = mapped_column(String(32), default="")
    country: Mapped[str] = mapped_column(String(16), default="")
    subscriber_count: Mapped[int] = mapped_column(default=0)
    channel_view_count: Mapped[int] = mapped_column(default=0)
    channel_video_count: Mapped[int] = mapped_column(default=0)
    sections_json: Mapped[str] = mapped_column(Text, default="[]")
    profile_synced_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    banner_rotation_days: Mapped[int] = mapped_column(default=0)  # 0 = off, else 7 | 15 | 30 | 60 | 90
    banner_theme_index: Mapped[int] = mapped_column(default=0)
    banner_tagline: Mapped[str] = mapped_column(String(120), default="")
    focus_topics: Mapped[str] = mapped_column(Text, default="")  # comma-separated; empty = auto from description/keywords/videos
    banner_last_updated_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Banner studio choices (JSON): background (gradient | auto | asset:<id>), logo asset, title / tagline fonts.
    banner_style: Mapped[str] = mapped_column(Text, default="")

    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    token_expiry: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    signin_expired: Mapped[bool] = mapped_column(default=False)  # Google ended the sign-in; only a reconnect fixes it

    connected_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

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
    published_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    duration_seconds: Mapped[int] = mapped_column(default=0)

    view_count: Mapped[int] = mapped_column(default=0)
    like_count: Mapped[int] = mapped_column(default=0)
    comment_count: Mapped[int] = mapped_column(default=0)

    content_tag: Mapped[str] = mapped_column(String(32), default="")
    # funny | tutorial | trading | vlog | educational | other — set by hand on
    # /channel for now; see app/tasks.py for the auto-tagging TODO. Used to
    # answer "which kind of video gets the most response on our channel".

    synced_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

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
    published_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    synced_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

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

    captured_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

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
    checked_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    asset: Mapped[ContentAsset] = relationship(back_populates="copyright_check")


class BackgroundJob(Base):
    """One background task run, logged for the /jobs page: every task in
    app/tasks.py (and the agents) logs itself via app/jobs.py::track_job.
    """

    __tablename__ = "background_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_name: Mapped[str] = mapped_column(String(100))
    related_kind: Mapped[str] = mapped_column(String(32), default="")
    # content_asset | youtube_channel | advisor
    related_id: Mapped[int | None] = mapped_column(nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="running")
    # running | succeeded | failed | needs_implementation
    error: Mapped[str] = mapped_column(Text, default="")

    started_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AdvisorBrief(Base):
    """One-paragraph studio review produced periodically by the Advisor Agent."""

    __tablename__ = "advisor_briefs"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    summary_text: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="smart_summary")  # ai | smart_summary
    generated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)


class PipelineStage(str, enum.Enum):
    research = "research"
    script = "script"
    production = "production"
    review = "review"
    publish = "publish"
    learn = "learn"
    done = "done"


class PipelineRun(Base):
    """One asset moving through the six-stage autonomous pipeline (app/agents/pipeline.py).

    `checkpoint` (JSON text) holds each finished stage's output, so a crash or restart
    resumes at `stage` instead of starting over.
    """

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    idea_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_ideas.id", ondelete="SET NULL"), nullable=True, index=True
    )

    stage: Mapped[PipelineStage] = mapped_column(
        Enum(PipelineStage, native_enum=False, length=16), default=PipelineStage.research
    )
    status: Mapped[str] = mapped_column(String(24), default="ready")
    # ready | running | waiting (timer: next_run_at) | awaiting_choice | awaiting_approval | blocked | failed | done
    checkpoint: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    next_run_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    lesson: Mapped[str] = mapped_column(Text, default="")  # Learn stage: what worked / what to try next
    performance: Mapped[str] = mapped_column(String(16), default="")  # over | on_par | under vs channel average

    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow, onupdate=_utcnow)


class ContentPlan(Base):
    """A dated series of videos made from one description (app/agents/planner.py)."""

    __tablename__ = "content_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    settings: Mapped[str] = mapped_column(Text)  # JSON of the form: see PlanCreate in app/routers/planner.py
    status: Mapped[str] = mapped_column(String(16), default="planning")
    # planning (the AI writes topics) | failed | draft (waits for Start) | active | paused
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)

    items: Mapped[list["PlanItem"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PlanItem.id"
    )


class PlanItem(Base):
    """One planned video. Once started, its PipelineRun and ContentAsset hold the real state."""

    __tablename__ = "plan_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("content_plans.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("pipeline_runs.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(255))
    points: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of topics to cover
    theme: Mapped[str] = mapped_column(String(255), default="")  # of its week
    format: Mapped[str] = mapped_column(String(16), default="ai_video")  # ai_video | facecam | long_video
    publish_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    started_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)  # stays set if the run is deleted

    plan: Mapped[ContentPlan] = relationship(back_populates="items")
    run: Mapped[PipelineRun | None] = relationship()


class ChannelStrategy(Base):
    """Onboarding answers for the Growth agent (app/agents/growth.py). One row per channel."""

    __tablename__ = "channel_strategies"

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("youtube_channels.id", ondelete="CASCADE"), unique=True, index=True
    )

    audience: Mapped[str] = mapped_column(Text, default="")
    goals: Mapped[str] = mapped_column(Text, default="")
    voice_tone: Mapped[str] = mapped_column(Text, default="")
    competitors: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of YouTube channel IDs (3-5)
    boundaries: Mapped[str] = mapped_column(Text, default="")  # topics/styles to avoid
    niches: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of keys of app.news.NICHES
    news_feeds: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of the user's own RSS/Atom links
    ideas_refreshed_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)

    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow, onupdate=_utcnow)


class ContentIdea(Base):
    """A ranked video idea. Persistent memory for the Growth agent: rejected/made ideas are
    never suggested again (unique `title_key` per channel, filtered in the list query).
    """

    __tablename__ = "content_ideas"
    __table_args__ = (UniqueConstraint("channel_id", "title_key", name="uq_idea_channel_title"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("youtube_channels.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_assets.id", ondelete="SET NULL"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(255))
    title_key: Mapped[str] = mapped_column(String(255))  # lowercased alphanumerics, for dedupe
    evidence_label: Mapped[str] = mapped_column(String(24))
    # competitor-backed | trend-backed | own-channel-backed | news-backed
    evidence_detail: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[int] = mapped_column(default=0)  # 0-100, rank within a refresh
    status: Mapped[str] = mapped_column(String(16), default="suggested")
    # suggested | approved | rejected | made

    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)
    decided_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)


class MediaAsset(Base):
    """One reusable file in the Asset library: music, B-roll, images, face clips, logos, sound effects.

    Renders pick from here instead of a fixed bundled file. `use_count`/`last_used_at` let the picker
    rotate, so consecutive videos don't all get the same track or clip.
    """

    __tablename__ = "media_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    kind: Mapped[str] = mapped_column(String(16), index=True)  # music | broll | image | face | logo | sfx
    title: Mapped[str] = mapped_column(String(255), default="")
    tags: Mapped[str] = mapped_column(Text, default="")  # comma-separated; matched against script lines
    file_path: Mapped[str] = mapped_column(String(1000))
    size_bytes: Mapped[int] = mapped_column(default=0)
    duration_s: Mapped[float] = mapped_column(default=0.0)
    rights_confirmed: Mapped[bool] = mapped_column(default=False)  # "I own it or have a licence"

    use_count: Mapped[int] = mapped_column(default=0)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=_utcnow)
