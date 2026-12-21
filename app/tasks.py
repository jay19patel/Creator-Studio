"""Background tasks: one per content-creation pipeline.

Runs in-process via app/worker.py (ThreadPoolExecutor) for the desktop sidecar —
no Redis or Celery required. Every task logs itself to BackgroundJob via
app.jobs.track_job so the Jobs view shows live status.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading

from app.database import SessionLocal
from app.jobs import track_job
from app.llm import classify_video_tag
from app.models import (
    ContentAsset,
    CopyrightCheck,
    NewsIdea,
    VideoComment,
    VideoStatsSnapshot,
    YouTubeChannel,
    YouTubeVideo,
)
from app.worker import enqueue
from app.youtube.service import YouTubeService, extract_channel_thumbnail, parse_duration

logger = logging.getLogger(__name__)

_active_sync_lock = threading.Lock()
_active_channel_syncs: set[int] = set()


def is_channel_sync_active(channel_db_id: int) -> bool:
    """Return True if a YouTube sync is currently running for this channel."""
    with _active_sync_lock:
        return channel_db_id in _active_channel_syncs


def _mark_sync_started(channel_db_id: int) -> bool:
    with _active_sync_lock:
        if channel_db_id in _active_channel_syncs:
            return False
        _active_channel_syncs.add(channel_db_id)
        return True


def _mark_sync_finished(channel_db_id: int) -> None:
    with _active_sync_lock:
        _active_channel_syncs.discard(channel_db_id)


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


def task_render_script_video(asset_id: int) -> None:
    """source_type in (script, news_short): render asset.script_text into a
    video using the style in asset.style (see app/styles.py for the preset
    list).

    TODO implementation:
      1. Look up the style's render template/config.
      2. Split the script into scenes/beats.
      3. Generate narration (TTS) per beat.
      4. Generate or select matching visuals per beat (stock, AI image, or
         kinetic-typography-only depending on style).
      5. Assemble, mux, export into the local workspace folder.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="render_script_video", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            asset.status = "processing"
            db.commit()

            # TODO: implement the pipeline described above.
            asset.status = "needs_implementation"
            asset.error = f"Script-to-video rendering ('{asset.style}' style) not implemented yet."
            job.status = "needs_implementation"
            db.commit()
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


def task_check_copyright(asset_id: int) -> None:
    """Run a copyright/Content-ID-style check against a rendered asset before
    it's presented as safe to publish.

    TODO implementation:
      1. Audio fingerprinting (e.g. chromaprint/acoustid) against a reference
         set, or call a third-party content-ID API if one is budgeted for.
      2. Visual fingerprinting for any reused footage.
      3. Record a clear/flagged verdict with details on what matched.
    This is advisory, not legal advice — a 'clear' result doesn't guarantee no
    future claim; say that in the UI wherever a result is shown.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="check_copyright", related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.error = "asset not found"
                return
            check = asset.copyright_check
            if check is None:
                check = CopyrightCheck(asset_id=asset.id)
                db.add(check)
            check.status = "needs_implementation"
            check.details = "Copyright/content-ID checking not implemented yet."
            check.checked_at = _utcnow()
            job.status = "needs_implementation"
            db.commit()
    finally:
        db.close()


def task_research_daily_news(owner_id: int) -> None:
    """Find today's tech/AI news worth a short (leaks, launches, model/API
    updates) and save them as NewsIdea rows for review on /sources. Shorts-only
    section — this never produces long-form ideas.

    TODO implementation:
      1. Pull candidates from a few sources: Google News RSS/API for
         "AI OR technology", Hacker News front page, a couple of trusted tech
         X/Twitter or subreddit feeds.
      2. De-dupe against existing NewsIdea rows (by source_url).
      3. Have an LLM read each candidate and write a 2-3 sentence summary +
         pick a category (tech | ai | leak | update), and skip anything too
         thin to make a 30-60s short out of.
      4. Save the survivors as NewsIdea(status="new").
      This can run on a schedule (Celery beat) once it's implemented, same as
      the "daily research" idea already noted for the main YouTube automation
      project.
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name="research_daily_news", related_kind="news_research", related_id=owner_id) as job:
            # TODO: implement the research + summarization described above,
            # scoped to this owner_id (or shared across all users if you'd
            # rather run it once globally — decide when you implement this).
            _ = NewsIdea  # keeps the import used until rows are actually written here
            job.status = "needs_implementation"
    finally:
        db.close()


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

            channel.channel_id = info["id"]
            channel.channel_title = info.get("snippet", {}).get("title", channel.channel_title)
            channel.thumbnail_url = extract_channel_thumbnail(info) or channel.thumbnail_url
            db.commit()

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
                    video.comment_count = int(stats.get("commentCount", 0))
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
        channel.channel_id = info["id"]
        channel.channel_title = info.get("snippet", {}).get("title", channel.channel_title)
        channel.thumbnail_url = extract_channel_thumbnail(info) or channel.thumbnail_url
        db.commit()
    except Exception:
        logger.warning("youtube_channel_profile_refresh_failed", extra={"channel_db_id": channel_db_id}, exc_info=True)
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
