"""Background tasks: one per content-creation pipeline.

Runs in-process via app/worker.py (ThreadPoolExecutor) for the desktop sidecar —
no Redis or Celery required. Every task logs itself to BackgroundJob via
app.jobs.track_job so the Jobs view shows live status.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading

from app.advisor_agent import ALLOWED_ADVISOR_INTERVALS, generate_and_save_advisor_brief
from app.banner_generator import pick_next_theme, render_channel_banner_png
from app.channel_analysis import generate_full_brand_kit
from app.database import SessionLocal
from app.jobs import track_job
from app.llm import classify_video_tag
from app.models import (
    ContentAsset,
    CopyrightCheck,
    VideoComment,
    VideoStatsSnapshot,
    YouTubeChannel,
    YouTubeVideo,
)
from app.worker import enqueue
from app.youtube.service import YouTubePermissionError, YouTubeService, apply_channel_profile_info, extract_channel_thumbnail, parse_duration

logger = logging.getLogger(__name__)

class _ActiveTaskRegistry:
    """Thread-safe tracker preventing duplicate concurrent runs for the same entity ID."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[int] = set()

    def is_active(self, entity_id: int) -> bool:
        with self._lock:
            return entity_id in self._active

    def start(self, entity_id: int) -> bool:
        with self._lock:
            if entity_id in self._active:
                return False
            self._active.add(entity_id)
            return True

    def finish(self, entity_id: int) -> None:
        with self._lock:
            self._active.discard(entity_id)


_channel_sync_registry = _ActiveTaskRegistry()
_banner_job_registry = _ActiveTaskRegistry()


def is_channel_sync_active(channel_db_id: int) -> bool:
    """Return True if a YouTube sync is currently running for this channel."""
    return _channel_sync_registry.is_active(channel_db_id)


def _mark_sync_started(channel_db_id: int) -> bool:
    return _channel_sync_registry.start(channel_db_id)


def _mark_sync_finished(channel_db_id: int) -> None:
    _channel_sync_registry.finish(channel_db_id)


def is_banner_refresh_active(channel_db_id: int) -> bool:
    """Return True if a banner refresh job is currently running for this channel."""
    return _banner_job_registry.is_active(channel_db_id)


def _mark_banner_started(channel_db_id: int) -> bool:
    return _banner_job_registry.start(channel_db_id)


def _mark_banner_finished(channel_db_id: int) -> None:
    _banner_job_registry.finish(channel_db_id)


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _parse_rfc3339(value: str) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _load_asset(db, asset_id: int) -> ContentAsset | None:
    return db.get(ContentAsset, asset_id)


def task_cut_shorts_from_youtube(asset_id: int) -> None:
    """source_type == youtube_url_clip: download a YouTube video, find the best
    highlight segment(s), cut them, and lay typography over the result.

    TODO implementation:
      1. Download the source with yt-dlp (respect its ToS; store only what the
         user has rights to use) -> local tmp file.
      2. Transcribe with faster-whisper to get a time-aligned script.
      3. Score segments for "highlight-worthiness" (an LLM pass over the
         transcript, or a simple heuristic: keyword density / audio energy
         peaks) and pick the best 15-60s window(s).
      4. Cut with ffmpeg (-ss/-to, stream copy where possible).
      5. Burn in captions/typography (e.g. ffmpeg drawtext, or a Remotion-style
         render pipeline) and loudness-normalize audio.
      6. Save output into the local workspace folder (app/media_store.py), run
         task_check_copyright on the result before it's shown as ready.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="cut_shorts_from_youtube", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = "Shorts-from-URL pipeline not implemented yet."
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


def task_regenerate_video(asset_id: int) -> None:
    """source_type == youtube_url_regenerate: recreate a whole video from a
    reference link using original audio (TTS) and visuals.

    TODO implementation:
      1. Download + transcribe the source (shares step 1-2 with the shorts task
         — factor into a shared helper once both are implemented).
      2. Rewrite the script in the user's voice/brand via an LLM pass, keeping
         facts but changing wording enough to be original, not a copy.
      3. Generate new narration audio (TTS) and new visuals (kinetic typography,
         stock B-roll, or AI-generated images per scene).
      4. Assemble with ffmpeg/Remotion, mux audio+video, normalize loudness.
      5. Save into the local workspace folder, then run task_check_copyright — a "regenerated" video
         still needs a check since source facts/structure may be retained.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="regenerate_video", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = "Regenerate pipeline not implemented yet."
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


def _channel_branding(db: Session, owner_id: int) -> tuple[str, str]:
    """Return `(handle, channel_title)` for the owner's primary connected YouTube channel."""
    from sqlalchemy import select

    ch = (
        db.execute(
            select(YouTubeChannel)
            .where(YouTubeChannel.owner_id == owner_id)
            .order_by(YouTubeChannel.id.asc())
        )
        .scalars()
        .first()
    )
    if ch is None:
        return "@njtechstudio", "NJ Tech Studio"
    title = (ch.channel_title or "NJ Tech Studio").strip()
    handle = (ch.handle or "").strip()
    if not handle:
        clean = "".join(c for c in title.lower() if c.isalnum()) or "creatorstudio"
        handle = f"@{clean}"
    return handle, title


def task_render_script_video(asset_id: int) -> None:
    """Render a Shorts ContentAsset into a voiced, animated 9:16 MP4 via HyperFrames + edge-tts + FFmpeg."""
    from app.config import get_settings
    from app.studio_engine import StudioRenderError, render_short_video

    db = SessionLocal()
    try:
        with track_job(db, task_name="render_script_video", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.status = "failed"
                job.error = "asset not found"
                return
            if asset.kind != "short":
                asset.status = "failed"
                asset.error = "Only Shorts (9:16) are supported for script-to-video right now."
                job.status = "failed"
                job.error = asset.error
                db.commit()
                return
            if not (asset.script_text or "").strip():
                asset.status = "failed"
                asset.error = "Cannot render: script text is empty."
                job.status = "failed"
                job.error = asset.error
                db.commit()
                return

            asset.status = "processing"
            asset.error = ""
            db.commit()

            handle, name = _channel_branding(db, asset.owner_id)
            try:
                result = render_short_video(
                    asset,
                    workspace_dir=get_settings().workspace_path,
                    channel_handle=handle,
                    channel_name=name,
                )
            except (StudioRenderError, Exception) as exc:
                asset.status = "failed"
                asset.error = str(exc)[:500]
                job.status = "failed"
                job.error = asset.error
                db.commit()
                return

            asset.output_path = result["output_path"]
            asset.status = "done"
            asset.error = ""
            try:
                from app.studio_engine.thumbnail import generate_asset_thumbnail, generate_youtube_metadata

                if not asset.thumbnail_path:
                    asset.thumbnail_path = generate_asset_thumbnail(asset, channel_name=name)
                if not (asset.youtube_description or "").strip() or not (asset.youtube_tags or "").strip():
                    primary_ch = (
                        db.query(YouTubeChannel)
                        .filter_by(owner_id=asset.owner_id)
                        .order_by(YouTubeChannel.id.asc())
                        .first()
                    )
                    meta = generate_youtube_metadata(asset, primary_ch)
                    if not (asset.youtube_description or "").strip():
                        asset.youtube_description = meta["description"]
                    if not (asset.youtube_tags or "").strip():
                        asset.youtube_tags = meta["tags"]
            except Exception:
                logger.warning("post_render_thumbnail_or_meta_failed", extra={"asset_id": asset_id}, exc_info=True)
            db.commit()
            logger.info(
                "script_video_rendered",
                extra={"asset_id": asset_id, "output_path": asset.output_path, "voice": result["voice_used"]},
            )
    finally:
        db.close()


def task_extract_script_from_video(asset_id: int) -> None:
    """source_type == video_to_script: given asset.source_url (a reference
    video), produce a condensed short-form script in asset.script_text that
    covers the same content as the original, just long -> short.
    asset.target_output ("ai_video" or "facecam") says what the Script Studio
    page should offer once this script exists — this task only produces the
    script, it never renders or redirects.

    TODO implementation:
      1. Download the video (yt-dlp) and transcribe it (faster-whisper).
      2. Have an LLM condense the transcript into a short-form script that
         keeps the same point/structure but cuts it down to short length —
         not a highlight clip (that's task_cut_shorts_from_youtube), a
         rewritten script.
      3. Save the result into asset.script_text and flip status to "done" —
         at that point the Script Studio asset page can offer "Render as AI
         video" (-> task_render_script_video) or "Record as facecam"
         (-> redirect into app/routers/record.py's flow) based on
         asset.target_output.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="extract_script_from_video", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = "Script extraction from a reference video not implemented yet."
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


def task_generate_pdf_report(asset_id: int) -> None:
    """kind == pdf: generate a PDF pack (e.g. thumbnail sheet, script+shotlist
    document) for an asset, for offline review or handoff.

    TODO implementation:
      1. Gather the asset's script/thumbnail/metadata.
      2. Lay it out with reportlab or weasyprint.
      3. Save the PDF into the local workspace folder.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="generate_pdf_report", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = "PDF/thumbnail pack generation not implemented yet."
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


def task_process_facecam_recording(asset_id: int) -> None:
    """source_type == facecam_recording: take the raw webcam+mic recording at
    asset.output_path (saved by POST /record/{id}/upload) and turn it into a
    polished short: background music under the voice, burned-in typography
    captions, dead air trimmed.

    TODO implementation:
      1. Transcribe with faster-whisper for a time-aligned script (the
         teleprompter script the user read from is a good prior/hint, but the
         real transcript should drive caption timing, not the draft text).
      2. Trim leading/trailing silence and long pauses (ffmpeg silencedetect).
      3. Pick a royalty-free background track — the main Hello-Guys
         creative_studio module already has a working MusicTrack library to
         borrow the approach from — and duck its volume under the voice
         (ffmpeg sidechaincompress, or simpler: a fixed -18dB bed level).
      4. Burn in kinetic-typography captions synced to the transcript (same
         rendering approach as task_render_script_video, once that exists).
      5. Export as a 9:16 short into the same workspace folder.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="process_facecam_recording", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = "Facecam post-processing (music + typography) not implemented yet."
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


_RISKY_COPYRIGHT_TERMS = (
    "full movie",
    "leaked song",
    "reupload",
    "pirated",
    "copyrighted music",
    "official audio",
    "free download mp3",
)


def task_check_copyright(asset_id: int) -> None:
    """Run a local advisory pre-upload readiness & copyright risk check on a ContentAsset.

    Marks the asset 'clear' (greenflag) when basic metadata/safety checks pass, or
    'flagged' with clear reasons if risky terms or missing essentials are detected.
    Note: this is advisory only — YouTube runs final Content ID verification on upload.
    """
    from pathlib import Path

    db = SessionLocal()
    try:
        with track_job(db, task_name="check_copyright", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.status = "failed"
                job.error = "asset not found"
                return
            check = asset.copyright_check
            if check is None:
                check = CopyrightCheck(asset_id=asset.id)
                db.add(check)

            issues: list[str] = []
            text_blob = f"{asset.title} {asset.script_text} {asset.source_url}".lower()
            matched_terms = [t for t in _RISKY_COPYRIGHT_TERMS if t in text_blob]
            if matched_terms:
                issues.append(f"Risky keyword(s) found: {', '.join(matched_terms)}.")
            if not (asset.title or "").strip():
                issues.append("Title is empty.")
            if not asset.output_path:
                issues.append("No rendered video file yet. Record in Facecam or render the video before scheduling.")
            else:
                media = Path(asset.output_path)
                if not media.exists() or media.stat().st_size == 0:
                    issues.append("Video file is missing or empty on disk.")

            check.checked_at = _utcnow()
            if issues:
                check.status = "flagged"
                check.details = " ".join(issues) + " (Advisory check — fix before scheduling.)"
            else:
                check.status = "clear"
                check.details = "Greenflag: video file verified on disk and ready to schedule. (Advisory only — YouTube performs final Content ID check on upload.)"
            db.commit()
    finally:
        db.close()


def _merge_if_duplicate_channel(db, channel: YouTubeChannel, info: dict, sections: list[dict] | None) -> YouTubeChannel:
    """If a pending row resolves to an existing channel_id, merge tokens onto the existing row."""
    real_id = str(info.get("id") or "")
    if not real_id or real_id == channel.channel_id:
        apply_channel_profile_info(channel, info, sections=sections)
        db.commit()
        return channel

    existing = (
        db.query(YouTubeChannel)
        .filter(YouTubeChannel.channel_id == real_id, YouTubeChannel.id != channel.id)
        .one_or_none()
    )
    if existing is not None:
        existing.access_token_enc = channel.access_token_enc or existing.access_token_enc
        if channel.refresh_token_enc:
            existing.refresh_token_enc = channel.refresh_token_enc
        existing.token_expiry = channel.token_expiry or existing.token_expiry
        apply_channel_profile_info(existing, info, sections=sections)
        db.delete(channel)
        db.commit()
        db.refresh(existing)
        logger.info("merged_duplicate_pending_channel", extra={"removed_id": channel.id, "kept_id": existing.id})
        return existing

    apply_channel_profile_info(channel, info, sections=sections)
    db.commit()
    return channel


def task_sync_youtube_channel(channel_db_id: int) -> None:
    """Pull a connected channel's video list + view/like/comment stats via the
    YouTube Data API v3, take today's stats snapshot for each video (so
    reaction over time is a trend, not just a current number), sync each
    video's top comments, and auto-tag any still-untagged video by content
    type (app/llm.py) — set LLM_MODEL in .env to turn that last part on; it's
    a no-op without it, and never overwrites a tag set by hand on /channel.
    Fully implemented (see app/youtube/service.py for exactly what fields the
    API gives us, and the one it doesn't: dislikes — that needs the YouTube
    Analytics API instead, still a TODO below).

    Runs once per channel per call; task_daily_sync_all_channels below is
    what fires this for every connected channel once a day via Celery beat.

    Not yet implemented (left as a TODO, since both need design decisions
    first rather than being a direct API read):
      - Per-video traffic/retention/revenue via the separate YouTube
        Analytics API (youtubeAnalytics/v2) — also the only place dislikes
        are still visible, to the channel owner only.
      - Publishing a rendered ContentAsset to this channel (videos().insert) —
        must be gated behind an explicit user confirmation, never automatic.
    """
    if not _mark_sync_started(channel_db_id):
        logger.info("youtube_channel_sync_skipped_already_running", extra={"channel_db_id": channel_db_id})
        return
    db = SessionLocal()
    try:
        with track_job(db, task_name="sync_youtube_channel", related_kind="youtube_channel", related_id=channel_db_id) as job:
            channel = db.get(YouTubeChannel, channel_db_id)
            if channel is None:
                job.error = "channel not found"
                return

            svc = YouTubeService(channel, db)
            info = svc.fetch_my_channel()
            if not info:
                job.status = "failed"
                job.error = "YouTube returned no channel for these credentials."
                return

            sections = svc.fetch_channel_sections()
            channel = _merge_if_duplicate_channel(db, channel, info, sections)

            uploads_playlist = info.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if uploads_playlist:
                video_ids = svc.fetch_uploaded_video_ids(uploads_playlist)
                for item in svc.fetch_video_stats(video_ids):
                    video = (
                        db.query(YouTubeVideo)
                        .filter_by(channel_id=channel.id, video_id=item["id"])
                        .one_or_none()
                    )
                    if video is None:
                        video = YouTubeVideo(channel_id=channel.id, video_id=item["id"])
                        db.add(video)
                    snippet = item.get("snippet", {})
                    stats = item.get("statistics", {})
                    content = item.get("contentDetails", {})
                    video.title = snippet.get("title", "")
                    video.thumbnail_url = snippet.get("thumbnails", {}).get("medium", {}).get("url", "")
                    video.published_at = _parse_rfc3339(snippet.get("publishedAt", ""))
                    video.duration_seconds = parse_duration(content.get("duration", ""))
                    video.view_count = int(stats.get("viewCount", 0))
                    video.like_count = int(stats.get("likeCount", 0))
                    old_comment_count = video.comment_count or 0
                    new_comment_count = int(stats.get("commentCount", 0))
                    video.comment_count = new_comment_count
                    video.synced_at = _utcnow()
                    if not video.content_tag:
                        # Never overwrites a tag the user set by hand on /channel.
                        video.content_tag = classify_video_tag(video.title, snippet.get("description", ""))
                    db.flush()  # need video.id for the snapshot/comment rows below

                    today = _utcnow().date()
                    snapshot = (
                        db.query(VideoStatsSnapshot)
                        .filter_by(video_id=video.id, snapshot_date=today)
                        .one_or_none()
                    )
                    if snapshot is None:
                        snapshot = VideoStatsSnapshot(video_id=video.id, snapshot_date=today)
                        db.add(snapshot)
                    snapshot.view_count = video.view_count
                    snapshot.like_count = video.like_count
                    snapshot.comment_count = video.comment_count
                    snapshot.captured_at = _utcnow()

                    has_local_comments = (
                        db.query(VideoComment.id).filter_by(video_id=video.id).first() is not None
                    )
                    # PERF: only call commentThreads.list when count changed or never synced locally.
                    if new_comment_count > 0 and (old_comment_count != new_comment_count or not has_local_comments):
                        for c in svc.fetch_top_comments(video.video_id):
                            comment = (
                                db.query(VideoComment)
                                .filter_by(video_id=video.id, comment_id=c["id"])
                                .one_or_none()
                            )
                            if comment is None:
                                comment = VideoComment(video_id=video.id, comment_id=c["id"])
                                db.add(comment)
                            comment.author = c["author"]
                            comment.text = c["text"]
                            comment.like_count = c["like_count"]
                            comment.published_at = _parse_rfc3339(c["published_at"])
                            comment.synced_at = _utcnow()
            channel.last_synced_at = _utcnow()
            db.commit()
    finally:
        db.close()
        _mark_sync_finished(channel_db_id)


def task_refresh_channel_profile(channel_db_id: int) -> None:
    """Refresh only a linked channel's id, title, and avatar thumbnail."""
    db = SessionLocal()
    try:
        channel = db.get(YouTubeChannel, channel_db_id)
        if channel is None:
            return
        svc = YouTubeService(channel, db)
        info = svc.fetch_my_channel()
        if not info:
            logger.warning("youtube_channel_profile_empty", extra={"channel_db_id": channel_db_id})
            return
        sections = svc.fetch_channel_sections()
        _merge_if_duplicate_channel(db, channel, info, sections)
    except Exception:
        logger.warning("youtube_channel_profile_refresh_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
    finally:
        db.close()


def task_refresh_channel_banner(channel_db_id: int, forced_theme: str = "") -> None:
    """Generate a fresh 2560x1440 rotated banner PNG and push it live to YouTube."""
    if not _mark_banner_started(channel_db_id):
        logger.info("banner_refresh_skipped_already_running", extra={"channel_db_id": channel_db_id})
        return
    db = SessionLocal()
    try:
        with track_job(
            db,
            task_name="refresh_channel_banner",
            related_kind="youtube_channel",
            related_id=channel_db_id,
        ) as job:
            channel = db.get(YouTubeChannel, channel_db_id)
            if channel is None:
                job.status = "failed"
                job.error = "channel not found"
                return

            theme_key, next_idx = pick_next_theme(channel.banner_theme_index, forced_theme=forced_theme)
            tagline = (channel.banner_tagline or "").strip()
            if not tagline:
                kit = generate_full_brand_kit(channel, style=theme_key)
                tagline = kit["tagline"]

            png_path = render_channel_banner_png(
                title=channel.channel_title,
                tagline=tagline,
                handle=channel.handle or "",
                theme_key=theme_key,
            )

            svc = YouTubeService(channel, db)
            try:
                banner_url = svc.upload_channel_banner(png_path, "image/png")
                svc.update_channel_branding(banner_url=banner_url)
            except YouTubePermissionError as exc:
                job.status = "failed"
                job.error = str(exc)
                return

            channel.banner_url = banner_url
            channel.banner_theme_index = next_idx
            channel.banner_last_updated_at = _utcnow()
            db.commit()
            logger.info(
                "banner_refresh_completed",
                extra={"channel_db_id": channel_db_id, "theme": theme_key, "file": str(png_path)},
            )
    finally:
        db.close()
        _mark_banner_finished(channel_db_id)


def task_advisor_review(owner_id: int) -> None:
    """Run the Studio Advisor Agent and save a fresh one-paragraph Dashboard brief."""
    db = SessionLocal()
    try:
        with track_job(db, task_name="advisor_review", related_kind="advisor", related_id=owner_id):
            brief = generate_and_save_advisor_brief(db, owner_id)
            logger.info("advisor_brief_generated", extra={"owner_id": owner_id, "source": brief.source})
    finally:
        db.close()


def task_daily_sync_all_channels() -> None:
    """Sync every connected channel via the in-process worker."""
    db = SessionLocal()
    try:
        with track_job(db, task_name="daily_sync_all_channels", related_kind="", related_id=None) as job:
            channel_ids = [c.id for c in db.query(YouTubeChannel.id).all()]
            for cid in channel_ids:
                enqueue(task_sync_youtube_channel, cid)
    finally:
        db.close()
