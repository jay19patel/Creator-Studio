"""Background tasks: one per content-creation pipeline.

Runs in-process via app/worker.py (ThreadPoolExecutor) for the desktop sidecar —
no Redis or Celery required. Every task logs itself to BackgroundJob via
app.jobs.track_job so the Jobs view shows live status.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import shutil
import tempfile
import textwrap
import threading
from pathlib import Path

from app.banner_generator import pick_next_theme
from app.channel_analysis import generate_full_brand_kit
from app.channels import channel_for
from app.database import SessionLocal
from app.job_control import JobCancelled, checkpoint, fraction, report, span
from app.jobs import track_job
from app.llm import classify_video_tags, complete, condense
from app import asset_library
from app.media_store import asset_dir, load_cuts, raw_recording
from app.styles import TEACHING_VOICE
from app.models import (
    ChannelStrategy,
    ContentAsset,
    CopyrightCheck,
    VideoComment,
    VideoStatsSnapshot,
    YouTubeChannel,
    YouTubeVideo,
)
from app.studio_engine import audio_mux, director, facecam_edit, facecam_neon, matte, media_tools, narrator, scene_plan, stock, topic_clips
from app.studio_engine.images import generate_scene_image
from app.studio_engine.renderer import probe_duration_seconds
from app.youtube.service import YouTubePermissionError, YouTubeService, apply_channel_profile_info, parse_duration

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
uploads = _ActiveTaskRegistry()  # videos going to YouTube now, by hand or by the pipeline: never the same one twice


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


_MIN_FREE_GB = 3  # one Short needs about this much for its temporary frames


def _need_disk_space() -> None:
    """Stop before the slow voice step instead of failing on a full disk minutes later."""
    free_gb = shutil.disk_usage(tempfile.gettempdir()).free / 1e9
    if free_gb < _MIN_FREE_GB:
        raise RuntimeError(f"Only {free_gb:.1f} GB free on your Mac. Free up at least {_MIN_FREE_GB} GB, then make the video again.")


def _run_asset_task(task_name: str, asset_id: int, body) -> None:
    """Shared shell for the asset pipelines: load, mark processing, run `body(db, asset)`, then
    mark done or failed. `body` sets output fields and commits before calling other tasks
    (SQLite allows one writer, so a nested task would otherwise wait on this session's lock).
    """
    db = SessionLocal()
    try:
        with track_job(db, task_name=task_name, related_kind="content_asset", related_id=asset_id) as job:
            asset = _load_asset(db, asset_id)
            if asset is None:
                job.status = "failed"
                job.error = "asset not found"
                return
            asset.status = "processing"
            asset.error = ""
            asset.approved_at, asset.approved_by = None, ""  # an approval is only for the video that was watched
            db.commit()
            try:
                checkpoint()
                report(1, "Starting")
                body(db, asset)
            except Exception as exc:
                db.rollback()
                cancelled = isinstance(exc, JobCancelled)
                if not cancelled:
                    logger.warning("asset_task_failed", extra={"task": task_name, "asset_id": asset_id}, exc_info=True)
                asset = _load_asset(db, asset_id)
                asset.status = "failed"
                asset.error = "Cancelled by you." if cancelled else str(exc)[:500]
                job.status = "cancelled" if cancelled else "failed"
                job.error = "" if cancelled else asset.error
                db.commit()
                return
            if asset.status == "processing":
                asset.status = "done"
            db.commit()
    finally:
        db.close()


def _voice_notes(db, asset: ContentAsset) -> str:
    """The onboarding voice/boundaries of the video's channel, as prompt text ("" if not onboarded)."""
    channel = channel_for(db, asset.owner_id, asset.target_channel)
    strat = db.query(ChannelStrategy).filter_by(channel_id=channel.id).one_or_none() if channel else None
    if strat is None:
        return ""
    bits = [f"Voice and tone: {strat.voice_tone}" if strat.voice_tone else "",
            f"Never cover or imitate: {strat.boundaries}" if strat.boundaries else ""]
    return "\n".join(b for b in bits if b)


def _attach_thumbnail_and_metadata(db, asset: ContentAsset) -> None:
    """Best-effort thumbnail + YouTube description/tags for a freshly produced video."""
    try:
        from app.studio_engine.thumbnail import generate_asset_thumbnail, generate_youtube_metadata

        _handle, name = _channel_branding(db, asset)
        if not asset.thumbnail_path:
            asset.thumbnail_path = generate_asset_thumbnail(asset, channel_name=name)
        if not (asset.youtube_description or "").strip() or not (asset.youtube_tags or "").strip():
            meta = generate_youtube_metadata(asset, channel_for(db, asset.owner_id, asset.target_channel))
            asset.youtube_description = asset.youtube_description or meta["description"]
            asset.youtube_tags = asset.youtube_tags or meta["tags"]
    except Exception:
        logger.warning("post_render_thumbnail_or_meta_failed", extra={"asset_id": asset.id}, exc_info=True)


def _library_audio(db, asset: ContentAsset, kind: str) -> Path | None:
    """Rotate background music / transition sound from the Asset library (None if the library has none)."""
    if kind == "music":
        decided, track = director.music_for(db, asset)
        if decided:
            if track is not None:
                asset_library.mark_used(db, [track])
            return Path(track.file_path) if track is not None and Path(track.file_path).is_file() else None
    pick = asset_library.pick(db, asset.owner_id, kind, f"{asset.style} {asset.title} {asset.script_text[:300]}")
    if pick is None:
        return None
    asset_library.mark_used(db, [pick])
    return Path(pick.file_path)


def _transition_sfx(db, asset: ContentAsset) -> Path | None:
    """A whoosh-like library sound for scene changes (never a coin or an error buzz), else None (generated)."""
    pick = asset_library.pick(db, asset.owner_id, "sfx", "whoosh swoosh swipe transition", require_match=True)
    if pick is None:
        return None
    asset_library.mark_used(db, [pick])
    return Path(pick.file_path)


def _scene_media(db, asset: ContentAsset) -> list[dict]:
    media = scene_plan.attached_media(db, asset)
    asset_library.mark_used(db, [m["asset"] for m in media])
    return media


def _make_clip(db, asset: ContentAsset, src: Path, segments: list[dict], work: Path) -> None:
    """Cut the part of `src` that `asset.clip` names: a 9:16 Short with captions, or a plain part of the video."""
    clip = json.loads(asset.clip)
    spans, work = clip["spans"], work / str(asset.id)
    work.mkdir()
    if clip["mode"] != "topics":
        final = asset_dir(asset.id, asset.title, "Videos") / "video.mp4"
        media_tools.cut_piece(src, *spans[0], final)
    else:
        final = asset_dir(asset.id, asset.title, "Shorts") / "video.mp4"
        media_tools.cut_vertical(src, spans, matte.centre_of(src, spans), work / "clip.mp4")
        media_tools.finish_vertical(work / "clip.mp4", final, work, cues=media_tools.joined_cues(segments, spans))
        asset.script_text = " ".join(media_tools.transcript_text(segments, a - 0.05, b + 0.05) for a, b in spans)
    asset.output_path = str(final)
    asset.thumbnail_path = ""  # of the video before, when this one is cut again
    _attach_thumbnail_and_metadata(db, asset)
    db.commit()


def _clip_assets(db, asset: ContentAsset, job: dict, clips: list[dict]) -> list[int]:
    """One library item per clip: `asset` becomes the first, the others are new. Each keeps its own spans, so
    running one again cuts only that one."""
    name, ids = asset.title, []
    for n, clip in enumerate(clips, 1):
        item = asset if n == 1 else ContentAsset(
            owner_id=asset.owner_id, source_type=asset.source_type, source_url=asset.source_url, target_channel=asset.target_channel)
        item.kind = "short" if job["mode"] == "topics" else "long"
        own = "" if len(clips) == 1 and job["named"] else clip["title"]  # keep a title the user typed
        item.title = own or (f"{name} - part {n}" if len(clips) > 1 else name)
        item.clip, item.status = json.dumps({**job, "spans": clip["spans"]}), "processing"
        db.add(item)
        db.flush()
        ids.append(item.id)
    db.commit()
    return ids


def task_cut_shorts_from_youtube(asset_id: int) -> None:
    """source_type == youtube_url_clip: get the video (yt-dlp, or a file on this computer) and cut it as `asset.clip`
    asks: the best topics as captioned 9:16 Shorts, or plain parts by length or chapter. One library item per clip,
    each with its own copyright check and approval. Only use sources you have the rights to.
    """

    def body(db, asset):
        job = {"mode": "topics", "file": "", "seconds": 45, "count": 1, "named": True, **json.loads(asset.clip or "{}")}
        if not job["file"] and not (asset.source_url or "").strip():
            raise ValueError("Source URL is required.")
        with tempfile.TemporaryDirectory(prefix="cs-clip-") as tmp:
            work = Path(tmp)
            span(2, 25, "Getting the video")
            if job["file"]:
                src = Path(job["file"])
                if not src.is_file():
                    raise ValueError(f"The original video is not there any more: {src}")
            else:
                src = media_tools.download_media(asset.source_url, work, chapters=job["mode"] == "chapters")
            segments = []
            if job["mode"] == "topics":
                span(25, 50, "Transcribing speech")
                segments = media_tools.transcribe(src)
            ids = [asset.id]
            if not job.get("spans"):
                span(50, 60, "Finding the topics" if segments else "Finding the parts")
                if job["mode"] == "topics":
                    clips = topic_clips.by_topic(segments, seconds=job["seconds"], count=job["count"])
                elif job["mode"] == "chapters":
                    clips = topic_clips.by_chapter(media_tools.probe_banner(src))
                else:
                    clips = topic_clips.by_length(probe_duration_seconds(src), job["seconds"])
                ids = _clip_assets(db, asset, job, clips)
            failed, waiting = None, set(ids[1:])
            try:
                for n, clip_id in enumerate(ids):
                    a, b = 60 + 38 * n / len(ids), 60 + 38 * (n + 1) / len(ids)
                    span(a, b, f"Making video {n + 1} of {len(ids)}")
                    checkpoint()
                    item = db.get(ContentAsset, clip_id, populate_existing=True)
                    if item is None:
                        continue  # deleted while the ones before it were made
                    try:
                        _make_clip(db, item, src, segments, work)
                        if n:
                            item.status = "done"
                            db.commit()
                        task_check_copyright(clip_id)
                    except JobCancelled:
                        raise
                    except Exception as exc:  # one bad clip must not lose the others
                        logger.warning("clip_failed", extra={"asset_id": clip_id}, exc_info=True)
                        db.rollback()
                        if n == 0:
                            failed = exc
                        else:
                            db.query(ContentAsset).filter_by(id=clip_id).update({"status": "failed", "error": str(exc)[:500]})
                            db.commit()
                    waiting.discard(clip_id)
            finally:
                if waiting:  # stopped half way: nothing is working on these any more
                    db.rollback()
                    for item in db.query(ContentAsset).filter(ContentAsset.id.in_(waiting)):
                        item.status, item.error = "failed", "Stopped before it was made. Run it again to make it."
                    db.commit()
            if failed:
                raise failed

    _run_asset_task("cut_shorts_from_youtube", asset_id, body)


def _rewrite_script(transcript: str, title: str, voice_notes: str) -> str:
    """LLM rewrite into an original narration: same facts, new wording. No heuristic fallback —
    reusing the transcript verbatim would be a copy, so an unavailable model is an error.
    """
    target = max(60, min(800, int(len(transcript.split()) * 1.1)))  # never pad a short source into a long video
    return complete(
        "Rewrite this video transcript as an ORIGINAL narration script for a new YouTube video"
        f" titled '{title}'. Keep the facts and the order of ideas, but use completely different wording and"
        " do not reuse any sentence. Plain spoken text only: no markdown, headings, stage directions or"
        f" timestamps. About {target} words, and add no facts that are not in the transcript.\n{TEACHING_VOICE}\n{voice_notes}\n\nTranscript:\n{condense(transcript)}",
        max_tokens=4000, timeout=300,
    )


def _chunk_script(script: str, per_chunk: int = 2) -> list[str]:
    sentences = [t for t, _ in narrator.split_sentences([script])]
    return [" ".join(sentences[i : i + per_chunk]) for i in range(0, len(sentences), per_chunk)]


def _chunk_durations(chunks: list[str], units: list[dict], tail_s: float = 0.45) -> list[float]:
    """Seconds each chunk's image stays on screen: from its first sentence to the next chunk's first sentence."""
    starts, cursor = [], 0
    for chunk in chunks:
        starts.append(units[cursor]["start"])
        cursor += len(narrator.split_sentences([chunk]))
    ends = starts[1:] + [units[-1]["end"] + tail_s]
    return [round(e - s, 3) for s, e in zip(starts, ends)]


def _footage(db, asset: ContentAsset, line: str, used: set[int]) -> Path | None:
    """The user's own matching B-roll or image for a line. Only files whose rights they confirmed."""
    for kind in ("broll", "image"):
        blocked = used | {a.id for a in asset_library.candidates(db, asset.owner_id, kind) if not a.rights_confirmed}
        pick = asset_library.pick(db, asset.owner_id, kind, line, require_match=True, exclude=blocked)
        if pick is not None:
            used.add(pick.id)
            asset_library.mark_used(db, [pick])
            return Path(pick.file_path)
    return None


def _make_long_video(db, asset: ContentAsset, work: Path, start: int) -> None:
    """Narrate asset.script_text and show it as a captioned 16:9 video. Every scene uses the user's own footage when
    its tags match, else stock footage (with a key), else a made image. Progress runs from `start` to 97 percent."""
    chunks = _chunk_script(asset.script_text)
    voice_wav = work / "voice.wav"
    span(start, 55, "Recording voice-over")
    units, _voice = narrator.narrate_beats(chunks, voice_wav, ffmpeg_bin=media_tools.ffmpeg_bin())
    span(55, 90, "Making the scenes")
    terms = stock.search_terms(chunks) if stock.enabled() else [""] * len(chunks)
    own, links, scenes, at, cursor = set(), set(), [], 0.0, 0
    for i, (chunk, seconds) in enumerate(zip(chunks, _chunk_durations(chunks, units))):
        checkpoint()
        fraction(i / len(chunks), f"Making scene {i + 1}/{len(chunks)}")
        count = len(narrator.split_sentences([chunk]))
        words, cursor = [w for u in units[cursor : cursor + count] for w in u["words"]], cursor + count
        visual = _footage(db, asset, chunk, own)
        if visual is None:
            visual = work / f"stock{i:03d}.mp4"
            if not stock.fetch(terms[i], visual, links):
                visual = work / f"scene{i:03d}.png"
                generate_scene_image(chunk, visual, index=i)
        scene = work / f"part{i:03d}.mp4"
        frames = max(1, round((at + seconds) * 30) - round(at * 30))  # from the total, so rounding never adds up
        media_tools.wide_scene(visual, frames, media_tools.caption_cues([{"words": words}], offset=at - 0.02, per=7), scene, work)
        if visual.parent == work:
            visual.unlink(missing_ok=True)  # a long video would fill the disk with footage it no longer needs
        scenes.append(scene)
        at += seconds
    final = asset_dir(asset.id, asset.title, "Videos") / "video.mp4"
    span(90, 97, "Putting the video together")
    media_tools.join_scenes(scenes, voice_wav, final, work, music=_library_audio(db, asset, "music"))
    asset.output_path = str(final)


def task_regenerate_video(asset_id: int) -> None:
    """source_type == youtube_url_regenerate: download + transcribe the reference, rewrite it as an
    original script in the channel's voice (LLM required), narrate it through the TTS provider chain,
    and make a 16:9 video of it (see _make_long_video), then run task_check_copyright.
    """

    def body(db, asset):
        if not (asset.source_url or "").strip():
            raise ValueError("Source URL is required.")
        with tempfile.TemporaryDirectory(prefix="cs-regen-") as tmp:
            work = Path(tmp)
            span(2, 12, "Downloading the reference")
            audio = media_tools.download_media(asset.source_url, work, audio_only=True)
            span(12, 25, "Transcribing speech")
            segments = media_tools.transcribe(audio)
            transcript = media_tools.transcript_text(segments)
            if not transcript:
                raise ValueError("No speech found in the source video.")
            span(25, 40, "Writing an original script")
            asset.script_text = _rewrite_script(transcript, asset.title, _voice_notes(db, asset))
            db.commit()

            _make_long_video(db, asset, work, 40)
        _attach_thumbnail_and_metadata(db, asset)
        db.commit()
        task_check_copyright(asset.id)

    _run_asset_task("regenerate_video", asset_id, body)


def _channel_branding(db, asset: ContentAsset) -> tuple[str, str]:
    """Return `(handle, channel_title)` for the YouTube channel this video goes to."""
    ch = channel_for(db, asset.owner_id, asset.target_channel)
    if ch is None:
        return "", ""  # no channel linked: no made-up brand on the video
    title = (ch.channel_title or "").strip()
    handle = (ch.handle or "").strip()
    if not handle:
        clean = "".join(c for c in title.lower() if c.isalnum()) or "creatorstudio"
        handle = f"@{clean}"
    return handle, title


def task_render_script_video(asset_id: int) -> None:
    """Render a script into a voiced, animated 9:16 MP4 via HyperFrames + edge-tts + FFmpeg, or a 16:9 video for
    kind "long" (see _make_long_video), then run task_check_copyright."""

    def body(db, asset):
        from app.config import get_settings
        from app.studio_engine import render_short_video

        if not (asset.script_text or "").strip():
            raise ValueError("Cannot render: script text is empty.")
        _need_disk_space()
        if asset.kind == "long":
            with tempfile.TemporaryDirectory(prefix="cs-long-") as tmp:
                _make_long_video(db, asset, Path(tmp), 2)
            _attach_thumbnail_and_metadata(db, asset)
            db.commit()
            task_check_copyright(asset.id)
            return
        handle, name = _channel_branding(db, asset)
        result = render_short_video(
            asset,
            workspace_dir=get_settings().workspace_path,
            channel_handle=handle,
            channel_name=name,
            music_path=_library_audio(db, asset, "music"),
            sfx_path=_transition_sfx(db, asset),
            scene_media=_scene_media(db, asset),
            look=director.look_for(db, asset),
        )
        asset.output_path = result["output_path"]
        _attach_thumbnail_and_metadata(db, asset)
        db.commit()
        task_check_copyright(asset.id)

    _run_asset_task("render_script_video", asset_id, body)


def _extractive_summary(text: str, max_words: int = 140) -> str:
    """Fallback condense: keep the opening sentences, then evenly spaced ones, in order, up to `max_words`."""
    sentences = [t for t, _ in narrator.split_sentences([text])]
    picked, words = [], 0
    step = max(1, len(sentences) // 8)
    for i, sent in enumerate(sentences):
        if i < 2 or i % step == 0:
            n = len(sent.split())
            if words + n > max_words:
                break
            picked.append(sent)
            words += n
    return " ".join(picked)


def task_extract_script_from_video(asset_id: int) -> None:
    """source_type == video_to_script: download the reference audio with yt-dlp, transcribe with
    faster-whisper, and condense it to a 120-160 word short-form script in asset.script_text (LLM,
    else an extractive summary). It never renders — asset.target_output ("ai_video" | "facecam")
    tells the Script Studio page (or the pipeline's Production stage) what to build next.
    """

    def body(db, asset):
        if not (asset.source_url or "").strip():
            raise ValueError("Source URL is required.")
        with tempfile.TemporaryDirectory(prefix="cs-extract-") as tmp:
            work = Path(tmp)
            span(2, 35, "Downloading the reference")
            audio = media_tools.download_media(asset.source_url, work, audio_only=True)
            span(35, 70, "Transcribing speech")
            transcript = media_tools.transcript_text(media_tools.transcribe(audio))
        if not transcript:
            raise ValueError("No speech found in the reference video.")
        span(70, 97, "Writing the short script")
        try:
            script = complete(
                "Condense this transcript into a spoken short-form video script of 120-160 words. Keep the same"
                " point and structure, start with a hook, plain text only (no markdown or headings)."
                f"\n{TEACHING_VOICE}\n{_voice_notes(db, asset)}\n\nTranscript:\n{condense(transcript)}",
                max_tokens=450, timeout=120,
            )
        except Exception:
            logger.info("extract_script_llm_unavailable_using_extractive", exc_info=True)
            script = _extractive_summary(transcript)
        asset.script_text = script.strip()

    _run_asset_task("extract_script_from_video", asset_id, body)


def _render_pdf(asset: ContentAsset, out: Path) -> None:
    """A4 pages (150 dpi) drawn with Pillow: title/metadata/script text, then the thumbnail if any."""
    from PIL import Image, ImageDraw

    from app.banner_generator import _load_font

    w, h, margin = 1240, 1754, 100
    body_font, head_font = _load_font(30), _load_font(54)
    meta = [("Format", asset.kind), ("Source", asset.source_type), ("Visibility", asset.youtube_visibility),
            ("Description", asset.youtube_description), ("Tags", asset.youtube_tags), ("Script", asset.script_text)]
    lines: list[str] = []
    for label, value in meta:
        if (value or "").strip():
            lines += textwrap.wrap(f"{label}: {value}", 70, replace_whitespace=False) or [""]
            lines.append("")
    per_page = (h - 2 * margin - 120) // 40
    pages = []
    for i in range(0, max(len(lines), 1), per_page):
        page = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(page)
        draw.text((margin, margin), (asset.title or "Untitled")[:50], font=head_font, fill="black")
        for j, line in enumerate(lines[i : i + per_page]):
            draw.text((margin, margin + 120 + j * 40), line, font=body_font, fill=(40, 40, 40))
        pages.append(page)
    if asset.thumbnail_path and Path(asset.thumbnail_path).exists():
        with Image.open(asset.thumbnail_path) as thumb:
            thumb = thumb.convert("RGB")
            thumb.thumbnail((w - 2 * margin, h - 2 * margin))
            page = Image.new("RGB", (w, h), "white")
            page.paste(thumb, (margin, margin))
            pages.append(page)
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150)


def task_generate_pdf_report(asset_id: int) -> None:
    """kind == pdf: lay out the asset's title, metadata, script and thumbnail into a PDF under
    Reports/ (Pillow, no extra dependency) and point asset.output_path at it.
    """

    def body(db, asset):
        out = asset_dir(asset.id, asset.title, "Reports") / "report.pdf"
        span(10, 95, "Laying out the PDF")
        _render_pdf(asset, out)
        asset.output_path = str(out)

    _run_asset_task("generate_pdf_report", asset_id, body)


def task_process_facecam_recording(asset_id: int) -> None:
    """source_type == facecam_recording: edit the raw webcam take into a 9:16 short (see facecam_edit).
    The pauses approved after recording are cut, or silence detection drops dead air when there is no such
    list (video and audio stay in sync). faster-whisper times the TRIMMED cut and the script's own words
    become the captions. Each sentence gets a layout (face, punched-in face, visual over face, full-screen
    visual); library files attached to script lines sit on top of their line. Library music is ducked under
    the voice, a quiet whoosh marks a few layout changes, and the mix is loudness-normalised. Without HyperFrames or
    a transcript the edit stays on the face (captions need the transcript).
    """

    def body(db, asset):
        src = raw_recording(asset.id, asset.output_path)
        if src is None or src.stat().st_size == 0:
            raise FileNotFoundError("The recording file is missing or empty.")
        _need_disk_space()
        out_dir = asset_dir(asset.id, asset.title, "Shorts")
        with tempfile.TemporaryDirectory(prefix="cs-facecam-") as tmp:
            work = Path(tmp)
            trimmed = work / "trimmed.mp4"
            span(2, 20, "Removing pauses")
            media_tools.trim_spans(src, media_tools.detect_speech_spans(src, load_cuts(src)), trimmed)
            span(20, 40, "Transcribing for captions")
            try:
                segments = media_tools.transcribe(trimmed, prompt=asset.script_text or "")
            except media_tools.MediaToolError:
                logger.warning("facecam_captions_skipped", extra={"asset_id": asset.id}, exc_info=True)
                segments = []
            from app.config import get_settings
            from app.studio_engine.renderer import probe_duration_seconds

            duration = probe_duration_seconds(trimmed) or max((s["end"] for s in segments), default=1.0)
            words = facecam_edit.align_to_script([w for s in segments for w in s["words"]], asset.script_text or "")
            look = director.look_for(db, asset)
            neon = look.get("fx") in facecam_neon.FX
            beats = facecam_edit.split_beats(words, duration, **({"max_s": facecam_neon.MAX_BEAT_S} if neon else {}))
            # Library files attached to script lines, shown on top while the matching words are spoken.
            overlays = scene_plan.timed_overlays(_scene_media(db, asset), words)
            layouts = facecam_edit.plan_layouts(beats, overlays=overlays, **({"cycle": facecam_neon.CYCLE} if neon else {}))
            span(40, 55, "Cutting you out of the background", expected_s=max(15.0, duration * 2))  # ~65 ms a frame on CPU
            cutout = matte.make(trimmed, work / "matte.mp4")
            heads = facecam_edit.beat_heads(beats, cutout["heads"], *cutout["size"]) if cutout else None
            span(55, 75, "Animating the visuals", expected_s=max(20.0, duration * 1.1))
            handle, name = _channel_branding(db, asset)
            visuals = facecam_edit.render_visuals(asset, beats, layouts, work, look=look, handle=handle, brand=name)
            if visuals is None:
                layouts = facecam_edit.plan_layouts(beats, visuals=False)
            span(75, 88, "Cutting layouts & captions")
            edited = work / "edited.mp4"
            (facecam_neon if neon else facecam_edit).compose(trimmed, edited, work, beats=beats, layouts=layouts, visuals=visuals,
                matte=work / "matte.mp4" if cutout else None, heads=heads, accent=look.get("hot", look["accent"]))
            if overlays:
                span(88, 91, f"Adding {len(overlays)} of your files")
                box = {} if visuals is None else {"full": False, "box": facecam_neon.TOP_BOX if neon else facecam_edit.TOP_BOX}
                media_tools.overlay_media(edited, [{**o, **box} for o in overlays], work / "cutaways.mp4",
                                          backdrop="0xF6F7FB" if look["theme"] == "light" else "0x111827")
                edited = work / "cutaways.mp4"
            span(91, 97, "Music, sound effects & loudness")
            final = out_dir / "video.mp4"
            sfx = _transition_sfx(db, asset) or audio_mux.ensure_whoosh_sfx(get_settings().data_path / "studio_sounds", media_tools.ffmpeg_bin())
            facecam_edit.mix_audio(edited, final, work, duration=duration, changes=facecam_edit.transitions(beats, layouts),
                                   music=_library_audio(db, asset, "music"), sfx=sfx)
        asset.output_path = str(final)
        _attach_thumbnail_and_metadata(db, asset)
        db.commit()
        task_check_copyright(asset.id)

    _run_asset_task("process_facecam_recording", asset_id, body)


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
            used = [m["asset"] for m in scene_plan.attached_media(db, asset)] + [t for t in [director.music_for(db, asset)[1]] if t]
            unlicensed = [a.title for a in used if not a.rights_confirmed]
            if unlicensed:
                issues.append(f"Confirm you own or licensed these files in the Asset library: {', '.join(unlicensed[:5])}.")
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
        existing.signin_expired = False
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
    API gives us, and the one it doesn't: dislikes).

    Runs once per channel per call; app/scheduler.py::run_due_channel_syncs
    fires it for every connected channel on the Settings interval.

    Watch time, traffic sources and subscriber growth are read live by the
    Channel page instead (YouTubeService.fetch_analytics).
    """
    if not _mark_sync_started(channel_db_id):
        logger.info("youtube_channel_sync_skipped_already_running", extra={"channel_db_id": channel_db_id})
        return
    db = SessionLocal()
    try:
        with track_job(db, task_name="sync_youtube_channel", related_kind="youtube_channel", related_id=channel_db_id) as job:
            channel = db.get(YouTubeChannel, channel_db_id)
            if channel is None:
                job.status, job.error = "failed", "channel not found"
                return

            span(2, 10, "Reading the channel")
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
                stats = svc.fetch_video_stats(video_ids)
                tagged = {v.video_id for v in db.query(YouTubeVideo).filter_by(channel_id=channel.id) if v.content_tag}
                db.commit()  # the AI below is slow: hold no lock on the database meanwhile
                new_tags = classify_video_tags({
                    i["id"]: f"{i.get('snippet', {}).get('title', '')} | {i.get('snippet', {}).get('description', '')[:200]}"
                    for i in stats if i["id"] not in tagged
                })
                span(10, 98, "Syncing videos")
                for n, item in enumerate(stats):
                    fraction(n / max(1, len(stats)), f"Syncing videos {n + 1}/{len(stats)}")
                    video = (
                        db.query(YouTubeVideo)
                        .filter_by(channel_id=channel.id, video_id=item["id"])
                        .one_or_none()
                    )
                    if video is None:
                        video = YouTubeVideo(channel_id=channel.id, video_id=item["id"])
                        db.add(video)
                    snippet = item.get("snippet", {})
                    counts = item.get("statistics", {})
                    content = item.get("contentDetails", {})
                    old_comment_count = video.comment_count or 0
                    new_comment_count = int(counts.get("commentCount", 0))

                    # Slow calls (YouTube) come before the first write: SQLite allows one writer, so waiting on
                    # the network with a write open would lock every other save in the app.
                    # Never overwrites a tag the user set by hand on /channel.
                    tag = video.content_tag or new_tags.get(item["id"], "")
                    has_local_comments = (
                        video.id is not None and db.query(VideoComment.id).filter_by(video_id=video.id).first() is not None
                    )
                    # PERF: only call commentThreads.list when count changed or never synced locally.
                    comments = []
                    if new_comment_count > 0 and (old_comment_count != new_comment_count or not has_local_comments):
                        comments = svc.fetch_top_comments(item["id"])

                    video.title = snippet.get("title", "")
                    video.thumbnail_url = snippet.get("thumbnails", {}).get("medium", {}).get("url", "")
                    video.published_at = _parse_rfc3339(snippet.get("publishedAt", ""))
                    video.duration_seconds = parse_duration(content.get("duration", ""))
                    video.view_count = int(counts.get("viewCount", 0))
                    video.like_count = int(counts.get("likeCount", 0))
                    video.comment_count = new_comment_count
                    video.synced_at = _utcnow()
                    video.content_tag = tag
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

                    for c in comments:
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
                    db.commit()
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

            # Same renderer and saved style as the Banner studio; only the colour theme rotates.
            from app import banner_studio

            png_path, background = banner_studio.render(
                db, channel, style=banner_studio.load_style(channel), title=channel.channel_title,
                tagline=tagline, theme_key=theme_key,
            )

            svc = YouTubeService(channel, db)
            try:
                banner_url = svc.upload_channel_banner(png_path, "image/png")
                svc.update_channel_branding(banner_url=banner_url)
            except YouTubePermissionError as exc:
                job.status = "failed"
                job.error = str(exc)
                return
            if background is not None:
                asset_library.mark_used(db, [background])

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
