"""Autonomous content pipeline: Research -> Script -> Production -> Review -> Publish -> Learn.

Each stage handler writes its output into `PipelineRun.checkpoint` and the run row moves to the
next stage in the same commit, so a crash or restart resumes at the unfinished stage
(`resume_interrupted_runs`). Handlers either finish (return None) or `Hold` the run:
  waiting            a timer (`next_run_at`) — Learn's +24h / +7d checks
  awaiting_choice    only on runs from older versions, which stopped here to ask AI video or facecam
  awaiting_approval  Review is clear and needs a human click (`approve_run`)
  blocked            needs the human to fix something, then retry
Stages run through the same worker pools and `track_job` log as every other task.

Publish is a hard gate: it refuses any asset whose copyright check isn't "clear" or that has no
human approval (`ContentAsset.approved_at`). The one exception is a plan where the user switched on auto-publish:
its videos are approved as "Auto-publish" once the copyright check is clear, and only while that plan is running.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import growth
from app.database import SessionLocal
from app.channels import channel_for, channel_ref, has_token
from app.date_filters import as_utc
from app.job_control import JobCancelled, checkpoint, report
from app.jobs import track_job
from app.llm import complete_with_provider, extract_json
from app import job_control
from app.models import BackgroundJob, ContentAsset, ContentIdea, PipelineRun, PipelineStage, PlanItem, YouTubeChannel, YouTubeVideo
from app.studio_engine import director, narrator
from app.styles import HINDI_EDIT, LANGUAGES, TEACHING_VOICE
from app.tasks import (
    _ActiveTaskRegistry,
    task_check_copyright,
    task_extract_script_from_video,
    task_generate_pdf_report,
    task_process_facecam_recording,
    task_render_script_video,
    task_sync_youtube_channel,
    uploads,
)
from app.worker import enqueue
from app.youtube.service import YouTubeService

logger = logging.getLogger(__name__)

S = PipelineStage
NEXT = {S.research: S.script, S.script: S.production, S.production: S.review, S.review: S.publish, S.publish: S.learn, S.learn: S.done}
LEARN_CHECKS = (("24h", dt.timedelta(hours=24)), ("7d", dt.timedelta(days=7)))
OVER_RATIO, UNDER_RATIO = 1.25, 0.75
_MAX_LEARN_ATTEMPTS = 4
_ALLOWED_VISIBILITY = ("private", "unlisted", "public")
_running = _ActiveTaskRegistry()


@dataclass
class Hold:
    status: str  # waiting | awaiting_choice | awaiting_approval | blocked
    reason: str
    until: dt.datetime | None = None


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _channel(db: Session, run: PipelineRun, ck: dict) -> YouTubeChannel | None:
    """The channel this video is for: the asset knows once it exists, before that the run's checkpoint does."""
    asset = _asset(db, run)
    return channel_for(db, run.owner_id, asset.target_channel if asset else ck.get("channel", ""))


def _asset(db: Session, run: PipelineRun) -> ContentAsset | None:
    return db.get(ContentAsset, run.asset_id) if run.asset_id else None


def _provider(ck: dict, stage: str, name: str) -> None:
    ck.setdefault("providers", {})[stage] = name  # which AI provider really answered, per stage


def publish_gate(asset: ContentAsset) -> str | None:
    """Why this asset may not be published, or None when both gates pass."""
    cc = asset.copyright_check
    if cc is None or cc.status != "clear":
        return f"Copyright check is '{cc.status if cc else 'not run'}', not 'clear'."
    if asset.approved_at is None:
        return "A human has not approved this video yet."
    if not asset.output_path or not Path(asset.output_path).is_file():
        return "The video file is missing."
    return None


def is_due(run: PipelineRun, now: dt.datetime | None = None) -> bool:
    ref = now or _now()
    if run.status == "ready":
        return True
    return run.status == "waiting" and (run.next_run_at is None or as_utc(run.next_run_at) <= ref)


# ------------------------------------------------------------------ stage handlers

def _plan_text(ck: dict) -> str:
    """What a planned video must cover and its place in the series, or "" for a video made on its own."""
    plan = ck.get("plan")
    return f"{plan['brief']}\nMust cover: {'; '.join(plan['points'])}\n" if plan else ""


def _is_long(ck: dict) -> bool:
    return ck.get("plan", {}).get("format") == "long_video"


def _auto_publish(db: Session, ck: dict) -> bool:
    """Read from the plan itself, so switching it off or pausing the plan also counts for videos already started."""
    item = db.get(PlanItem, ck["plan"]["item_id"]) if ck.get("plan") else None
    return item is not None and item.plan.status == "active" and bool(json.loads(item.plan.settings).get("auto_publish"))


def _research(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    if "research" in ck:
        return None
    asset, idea = _asset(db, run), (db.get(ContentIdea, run.idea_id) if run.idea_id else None)
    topic = (idea.title if idea else "") or ck.get("topic") or (asset.title if asset else "")
    if not topic:
        raise ValueError("Nothing to research: the run has no idea, asset or topic.")
    brief: dict[str, Any] = {"topic": topic, "angle": "", "hook": "", "key_points": ck.get("plan", {}).get("points", [])}
    provider = "skipped"
    if asset is None:  # existing assets already carry their source material; ideas and topics need a brief
        channel = _channel(db, run, ck)
        try:
            raw, provider = complete_with_provider(
                f"Plan a YouTube {'video of 5 minutes' if _is_long(ck) else 'Short'} on: {topic}\n"
                f"{_plan_text(ck)}"
                f"{('Why this idea: ' + idea.evidence_detail) if idea else ''}\n"
                f"{growth.strategy_context(db, channel) if channel else ''}\n\n"
                'Reply with only JSON: {"angle": one sentence, "hook": an opening line under 15 words, "key_points": [3-4 short strings]}.',
                max_tokens=400, timeout=90,
            )
            data = extract_json(raw)
            brief.update(angle=str(data.get("angle", ""))[:300], hook=str(data.get("hook", ""))[:200],
                         key_points=brief["key_points"] or [str(p)[:200] for p in data.get("key_points", [])][:4])
        except Exception:
            logger.warning("pipeline_research_llm_unavailable", extra={"run_id": run.id}, exc_info=True)
            provider = "none"
    ck["research"] = {**brief, "evidence": f"{idea.evidence_label}: {idea.evidence_detail}" if idea else ""}
    _provider(ck, "research", provider)
    return None


def _natural_hindi(text: str) -> str:
    """Hindi and Hinglish scripts get a second pass for spoken grammar. The first text stays if that fails or cuts it."""
    if narrator.detect_language(text) != "hi":
        return text
    try:
        better = complete_with_provider(HINDI_EDIT + text, max_tokens=1200, timeout=120)[0].strip()
    except Exception:
        logger.warning("hindi_edit_failed", exc_info=True)
        return text
    same_size = 0.7 <= len(better.split()) / len(text.split()) <= 1.4
    return better if same_size and narrator.detect_language(better) == "hi" else text


def _script(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    if "script" in ck:
        return None
    asset = _asset(db, run)
    if asset is None:
        brief = ck["research"]
        channel = _channel(db, run, ck)
        long = _is_long(ck)
        text, provider = complete_with_provider(
            f"Write the spoken script for a {'full YouTube video of 650-850 words' if long else '9:16 YouTube Short of 110-150 words'}. The first sentence is a hook. Plain "
            f"sentences only — no markdown, headings, emoji, stage directions or hashtags.\n{TEACHING_VOICE}\n"
            f"{_plan_text(ck)}"
            f"{f'Write the script in {LANGUAGES[lang]}.' if (lang := ck.get('language')) else ''}\n"
            f"Topic: {brief['topic']}\nAngle: {brief['angle']}\nSuggested hook: {brief['hook']}\n"
            f"Key points: {'; '.join(brief['key_points'])}\n"
            f"{growth.strategy_context(db, channel) if channel else ''}",
            max_tokens=5000 if long else 1200, timeout=300 if long else 120,
        )
        idea = db.get(ContentIdea, run.idea_id) if run.idea_id else None
        asset = ContentAsset(
            owner_id=run.owner_id, title=brief["topic"][:255], kind="long" if long else "short", source_type="script",
            script_text=text.strip() if long else _natural_hindi(text.strip()), status="draft",  # director.choose picks the style
            target_channel=ck.get("channel", ""),
        )
        if plan := ck.get("plan"):
            asset.scheduled_for, asset.schedule_mode = dt.datetime.fromisoformat(plan["publish_at"]), "youtube"
        db.add(asset)
        db.flush()
        run.asset_id = asset.id
        if idea is not None:
            idea.status, idea.asset_id = "made", asset.id
        _provider(ck, "script", provider)
        ck["ask_format"] = not long  # AI video or facecam is a question for Shorts only
    elif asset.source_type == "video_to_script" and not (asset.script_text or "").strip():
        db.commit()  # release the write lock: the task below opens its own session
        task_extract_script_from_video(asset.id)
        db.expire_all()
        asset = _asset(db, run)
        if asset.status != "done":
            raise RuntimeError(asset.error or "Script extraction failed.")
        _provider(ck, "script", "extract_script_from_video")
    ck["script"] = {"asset_id": asset.id, "words": len((asset.script_text or "").split())}
    return None


def _production_task(asset: ContentAsset):
    if asset.kind == "pdf":
        return task_generate_pdf_report
    return {
        "script": task_render_script_video,
        "news_short": task_render_script_video,
        "video_to_script": task_render_script_video,
        "facecam_recording": task_process_facecam_recording,
    }.get(asset.source_type)


def _production(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    asset = _asset(db, run)
    prod = ck.get("production")
    if prod and asset.output_path == prod["output_path"] and Path(prod["output_path"]).is_file():
        return None  # resumed after the render already finished
    if ck.get("ask_format") and not director.info(asset).get("format"):
        if not director.info(asset):
            director.prepare(db, asset)
        director.choose(db, asset, ck.get("plan", ck).get("format") or "ai_video")
    if asset.source_type == "video_to_script" and asset.target_output == "facecam":
        return Hold("blocked", "Script is ready. Record it in Facecam (the pipeline renders AI video only), then retry.")
    if asset.source_type == "facecam_recording" and not asset.output_path:
        return Hold("blocked", "The script is ready. Record yourself with the teleprompter; the video is edited after that.")
    task = _production_task(asset)
    if task is None:
        raise ValueError(f"No production step for source type '{asset.source_type}'.")
    db.commit()  # release the write lock: the task below opens its own session
    task(asset.id)
    db.expire_all()
    asset = _asset(db, run)
    if asset.status != "done" or not asset.output_path:
        raise RuntimeError(asset.error or f"{task.__name__} did not produce a file.")
    ck["production"] = {"task": task.__name__, "output_path": asset.output_path}
    return None


def _review(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    asset = _asset(db, run)
    db.commit()
    task_check_copyright(asset.id)  # always re-run: the file or text may have changed since last time
    db.expire_all()
    asset = _asset(db, run)
    cc = asset.copyright_check
    if cc is None or cc.status != "clear":
        return Hold("blocked", f"Copyright check: {cc.status if cc else 'not run'}. {cc.details if cc else ''}".strip())
    if asset.approved_at is None and _auto_publish(db, ck):
        asset.approved_at, asset.approved_by = _now(), "Auto-publish"
    if asset.approved_at is None:
        return Hold("awaiting_approval", "Copyright check is clear. Waiting for your approval to publish.")
    ck["review"] = {"copyright": "clear", "approved_by": asset.approved_by, "approved_at": as_utc(asset.approved_at).isoformat()}
    return None


def _publish(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    asset = _asset(db, run)
    if reason := publish_gate(asset):  # defence in depth: Review already enforces this
        return Hold("blocked", reason)
    publish_at = None
    if not asset.youtube_video_id:
        channel = _channel(db, run, ck)
        if not has_token(channel):
            raise RuntimeError("Connect your YouTube channel in Settings before publishing.")
        scheduled = as_utc(asset.scheduled_for)
        if scheduled is not None and scheduled > _now() + dt.timedelta(minutes=2):
            publish_at = scheduled
        elif ck.get("plan"):
            run.stage = S.review  # nothing is uploaded yet, so the video can still be changed
            return Hold("blocked", "Its publish time has passed. Pick a new time in the Planner, then retry.")
        vis = asset.youtube_visibility if asset.youtube_visibility in _ALLOWED_VISIBILITY else "private"
        tags = [t.strip() for t in (asset.youtube_tags or "").replace("\n", ",").split(",") if t.strip()]
        thumb = Path(asset.thumbnail_path) if asset.thumbnail_path else None
        if not uploads.start(asset.id):
            raise RuntimeError("This video is being uploaded from its own page right now. Retry when that is done.")
        try:
            video_id = YouTubeService(channel, db).upload_video(
                Path(asset.output_path), title=asset.title, description=asset.youtube_description, tags=tags,
                privacy_status="private" if publish_at else vis, publish_at=publish_at, thumbnail_path=thumb,
            )
        finally:
            uploads.finish(asset.id)
        asset.youtube_video_id, asset.schedule_mode = video_id, "youtube"
        asset.target_channel = asset.target_channel or channel_ref(channel)  # stats must come from this same channel
        if publish_at:
            asset.upload_status = "scheduled"
        else:
            asset.upload_status, asset.uploaded_at = "uploaded", _now()
        db.commit()  # persist the id before anything else can fail: a retry must never upload twice
    base = publish_at or _now()
    ck["publish"] = {"video_id": asset.youtube_video_id, "at": _now().isoformat()}
    ck["learn"] = {"due": [{"label": label, "at": (base + delay).isoformat(), "done": False, "attempts": 0} for label, delay in LEARN_CHECKS]}
    return None


def views_per_day(views: int, published_at: dt.datetime, now: dt.datetime) -> float:
    return views / max((now - published_at).total_seconds() / 86400, 1.0)


def compare_to_average(video_vpd: float, others_vpd: list[float]) -> tuple[str, float | None, float | None]:
    """`(performance, channel_average, ratio)`; performance is over | on_par | under, or "" with no baseline."""
    if not others_vpd:
        return "", None, None
    avg = sum(others_vpd) / len(others_vpd)
    if avg <= 0:
        return "", avg, None
    ratio = video_vpd / avg
    return ("over" if ratio >= OVER_RATIO else "under" if ratio <= UNDER_RATIO else "on_par"), avg, ratio


def _lesson_fallback(performance: str, topic: str, ratio: float | None) -> str:
    if not performance:
        return f"Not enough history to compare \"{topic}\" yet. Keep publishing in the same niche to build a baseline."
    pace = f"{ratio:.1f}x your channel average views/day"
    return {
        "over": f"\"{topic}\" ran at {pace}. What worked: this angle and hook. Next: make a follow-up on the same theme.",
        "on_par": f"\"{topic}\" ran at {pace}. It matched your usual. Next: test a sharper hook or a more specific title.",
        "under": f"\"{topic}\" ran at {pace}. Next: try a stronger hook and a topic closer to your best performers.",
    }[performance]


def _learn(db: Session, run: PipelineRun, ck: dict) -> Hold | None:
    due = ck["learn"]["due"]
    pending = [d for d in due if not d["done"]]
    if not pending:
        return None
    check, now = pending[0], _now()
    at = dt.datetime.fromisoformat(check["at"])
    if now < at:
        return Hold("waiting", f"Next performance check ({check['label']}) is due {at:%Y-%m-%d %H:%M} UTC.", until=at)

    asset = _asset(db, run)
    channel = _channel(db, run, ck)
    if channel is None:
        return Hold("blocked", "The channel this video is on is not connected any more. Connect it again in Settings, then retry.")
    db.commit()
    task_sync_youtube_channel(channel.id)  # fresh stats + today's VideoStatsSnapshot
    db.expire_all()
    video = db.query(YouTubeVideo).filter_by(channel_id=channel.id, video_id=asset.youtube_video_id).one_or_none()
    if video is None or video.published_at is None:
        check["attempts"] += 1
        if check["attempts"] < _MAX_LEARN_ATTEMPTS:
            return Hold("waiting", "Video not in synced channel stats yet; retrying in 2h.", until=now + dt.timedelta(hours=2))
        check["done"], check["note"] = True, "No stats found after several syncs."
    else:
        published = as_utc(video.published_at)
        others = db.execute(
            select(YouTubeVideo).where(YouTubeVideo.channel_id == channel.id, YouTubeVideo.video_id != video.video_id,
                                       YouTubeVideo.published_at.is_not(None), YouTubeVideo.published_at < video.published_at)
            .order_by(YouTubeVideo.published_at.desc()).limit(10)
        ).scalars().all()
        # shortcut: views/day compares a fresh video's early rate to older videos' lifetime rate (biased toward "over"
        # at 24h); upgrade by comparing each video's views at the same age from VideoStatsSnapshot history.
        performance, avg, ratio = compare_to_average(
            views_per_day(video.view_count, published, now), [views_per_day(o.view_count, as_utc(o.published_at), now) for o in others]
        )
        idea = db.get(ContentIdea, run.idea_id) if run.idea_id else None
        lesson, provider = _lesson_fallback(performance, asset.title, ratio), "template"
        try:
            lesson, provider = complete_with_provider(
                f"A YouTube video titled \"{asset.title}\" got {video.view_count} views, {video.like_count} likes and "
                f"{video.comment_count} comments after {check['label']}; performance vs this channel's recent average: "
                f"{performance or 'unknown'}{f' ({ratio:.1f}x)' if ratio else ''}. It opened with: \"{(asset.script_text or '')[:160]}\". "
                f"Idea evidence: {idea.evidence_label if idea else 'n/a'}.\n"
                "Write ONE short entry (max 2 sentences, plain text): what worked, and what to try next.",
                max_tokens=120, timeout=60,
            )
            lesson = " ".join(lesson.split())[:400] if len(lesson.strip()) > 20 else _lesson_fallback(performance, asset.title, ratio)
        except Exception:
            logger.info("pipeline_learn_llm_unavailable", extra={"run_id": run.id}, exc_info=True)
        run.lesson, run.performance = lesson, performance
        _provider(ck, f"learn_{check['label']}", provider)
        check.update(done=True, views=video.view_count, ratio=round(ratio, 2) if ratio else None, performance=performance)
    left = [d for d in due if not d["done"]]
    if left:
        until = dt.datetime.fromisoformat(left[0]["at"])
        return Hold("waiting", f"Next performance check ({left[0]['label']}) is due {until:%Y-%m-%d %H:%M} UTC.", until=until)
    return None


_STAGE_STEP = {S.research: "Researching the idea", S.script: "Writing the script", S.production: "Making the video",
               S.review: "Checking copyright", S.publish: "Uploading to YouTube", S.learn: "Reading new YouTube stats"}

_NEEDS_VIDEO = (S.production, S.review, S.publish, S.learn)
HANDLERS = {S.research: _research, S.script: _script, S.production: _production, S.review: _review, S.publish: _publish, S.learn: _learn}


# ------------------------------------------------------------------ engine

def advance_run(run_id: int) -> None:
    """Run the run's current stage once. Safe to call repeatedly: a second call while one is running is a no-op."""
    if not _running.start(run_id):
        return
    follow_up = False
    db = SessionLocal()
    try:
        run = db.get(PipelineRun, run_id)
        if run is None or not is_due(run):
            return
        stage = run.stage
        run.status = "running"
        db.commit()
        ck = json.loads(run.checkpoint or "{}")
        try:
            with track_job(db, task_name=f"pipeline_{stage.value}", related_kind="pipeline_run", related_id=run_id):
                checkpoint()
                report(3, _STAGE_STEP[stage])
                if stage in _NEEDS_VIDEO and _asset(db, run) is None:
                    raise ValueError("The video of this run was deleted, so it can't continue. Delete the run.")
                hold = HANDLERS[stage](db, run, ck)
        except Exception as exc:
            db.rollback()
            run = db.get(PipelineRun, run_id)
            # A cancel lands as the stage's own error (e.g. "Cancelled by you."); Retry resumes from the checkpoint.
            run.status, run.error = "failed", ("Cancelled by you. Press Retry to continue." if isinstance(exc, JobCancelled) else str(exc)[:500])
            db.commit()
            if not isinstance(exc, JobCancelled):
                logger.warning("pipeline_stage_failed", extra={"run_id": run_id, "stage": stage.value}, exc_info=True)
            return
        run = db.get(PipelineRun, run_id)
        run.error = ""
        if hold is not None:
            run.status, run.next_run_at = hold.status, hold.until
            ck["hold"] = hold.reason
        else:
            ck.pop("hold", None)
            run.stage = NEXT[stage]
            run.status = "done" if run.stage == S.done else "ready"
            run.next_run_at = None
            follow_up = run.status == "ready"
        run.checkpoint = json.dumps(ck, default=str)
        db.commit()
        next_heavy = run.stage == S.production
    finally:
        db.close()
        _running.finish(run_id)
    if follow_up:
        enqueue(advance_run, run_id, heavy=next_heavy)


def resume_interrupted_runs(db: Session) -> int:
    """At startup: a run left 'running' by a crash goes back to 'ready' at the same stage."""
    runs = db.query(PipelineRun).filter(PipelineRun.status == "running").all()
    for run in runs:
        run.status = "ready"
    db.commit()
    return len(runs)


# ------------------------------------------------------------------ actions used by the API

def start_run(db: Session, owner_id: int, *, idea_id: int | None = None, asset_id: int | None = None, topic: str = "",
              plan_item: PlanItem | None = None, plan: dict | None = None, fmt: str = "", language: str = "", channel: str = "") -> PipelineRun:
    """`channel` is the YouTube id to publish on; an idea always goes to the channel it was found for."""
    topic = topic.strip()
    if not (idea_id or asset_id or topic):
        raise ValueError("Pick an idea, an existing asset, or type a topic.")
    if idea_id:
        idea = db.get(ContentIdea, idea_id)
        idea_channel = db.get(YouTubeChannel, idea.channel_id) if idea else None
        if idea is None or idea_channel is None or idea_channel.owner_id != owner_id:
            raise ValueError("Idea not found.")
        channel = channel_ref(idea_channel)
        if idea.status not in ("suggested", "approved"):
            raise ValueError(f"This idea is already '{idea.status}'.")
    if asset_id:
        asset = db.get(ContentAsset, asset_id)
        if asset is None or asset.owner_id != owner_id:
            raise ValueError("Asset not found.")
    clash = db.query(PipelineRun).filter(
        PipelineRun.owner_id == owner_id, PipelineRun.status.notin_(("done", "failed")),
        (PipelineRun.idea_id == idea_id) if idea_id else (PipelineRun.asset_id == asset_id) if asset_id else PipelineRun.id < 0,
    ).first()
    if clash:
        raise ValueError(f"Pipeline run #{clash.id} is already active for this item.")
    ck = {"topic": topic, "format": fmt, "language": language, "channel": channel, **({"plan": plan} if plan else {})}
    if asset_id and fmt and asset.source_type in ("script", "video_to_script"):
        ck["ask_format"] = True  # look, music and clips are picked just before the video is made
    run = PipelineRun(owner_id=owner_id, idea_id=idea_id, asset_id=asset_id, checkpoint=json.dumps(ck))
    db.add(run)
    if plan_item is not None:  # same commit, so a crash can never start one planned video twice
        db.flush()
        plan_item.run_id, plan_item.started_at = run.id, _now()
    db.commit()
    db.refresh(run)
    enqueue(advance_run, run.id)
    return run


def approve_run(db: Session, run: PipelineRun, approved_by: str) -> PipelineRun:
    """The human approval click. Only valid while Review is waiting on it (so copyright is already clear)."""
    if run.stage != S.review or run.status != "awaiting_approval":
        raise ValueError("This run is not waiting for approval.")
    asset = _asset(db, run)
    if asset is None:
        raise ValueError("The video of this run was deleted.")
    if asset.status in ("queued", "processing"):
        raise ValueError("A new version of this video is being made. Watch that one, then approve it.")
    asset.approved_at, asset.approved_by = _now(), approved_by[:255]
    run.status = "ready"
    db.commit()
    enqueue(advance_run, run.id)
    return run


def retry_run(db: Session, run: PipelineRun) -> PipelineRun:
    if run.status not in ("failed", "blocked"):
        raise ValueError("Only failed or blocked runs can be retried.")
    return _continue(db, run)


def _continue(db: Session, run: PipelineRun) -> PipelineRun:
    run.status, run.error = "ready", ""
    db.commit()
    enqueue(advance_run, run.id, heavy=run.stage == S.production)
    return run


def make_video(db: Session, asset: ContentAsset) -> PipelineRun:
    """Make (or make again) the video for an asset whose format is chosen and whose material is ready. Continues
    the run that waits for it, or starts one, so every video gets the same copyright check and approval."""
    run = db.query(PipelineRun).filter(PipelineRun.asset_id == asset.id).order_by(PipelineRun.id.desc()).first()
    if run is None or run.status == "done":
        return start_run(db, asset.owner_id, asset_id=asset.id)
    if run.status in ("ready", "running", "paused"):
        raise ValueError("This video is already being made.")
    if run.stage in (S.publish, S.learn):
        raise ValueError("This video is already being published.")
    if run.stage in (S.production, S.review):
        ck = json.loads(run.checkpoint or "{}")
        for key in ("production", "review", "hold"):
            ck.pop(key, None)
        run.checkpoint, run.stage = json.dumps(ck), S.production
        asset.approved_at, asset.approved_by = None, ""  # the approval was for the old video
    return _continue(db, run)


def _active_job(db: Session, run: PipelineRun) -> BackgroundJob | None:
    return (
        db.query(BackgroundJob)
        .filter(BackgroundJob.related_kind == "pipeline_run", BackgroundJob.related_id == run.id,
                BackgroundJob.status.in_(("running", "paused")))
        .order_by(BackgroundJob.id.desc())
        .first()
    )


def pause_run(db: Session, run: PipelineRun) -> PipelineRun:
    """Hold a run. Between stages it just stops advancing; mid-stage it freezes the running work."""
    if run.status in ("ready", "waiting"):
        ck = json.loads(run.checkpoint or "{}")
        ck["paused_from"] = run.status
        run.checkpoint, run.status = json.dumps(ck), "paused"
        db.commit()
    elif run.status == "running":
        job = _active_job(db, run)
        if job is None or not job_control.pause(job.id):
            raise ValueError("The stage has just finished; try again.")
        job.status = "paused"
        db.commit()
    else:
        raise ValueError(f"A {run.status.replace('_', ' ')} run can't be paused.")
    return run


def resume_run(db: Session, run: PipelineRun) -> PipelineRun:
    if run.status == "paused":
        ck = json.loads(run.checkpoint or "{}")
        run.status = ck.pop("paused_from", "ready")
        run.checkpoint = json.dumps(ck)
        db.commit()
        enqueue(advance_run, run.id, heavy=run.stage == S.production)
        return run
    job = _active_job(db, run) if run.status == "running" else None
    if job is None or job.status != "paused" or not job_control.resume(job.id):
        raise ValueError("This run is not paused.")
    job.status = "running"
    db.commit()
    return run


def cancel_run(db: Session, run: PipelineRun) -> PipelineRun:
    """Stop the stage that is running now. The run ends up 'failed' and Retry picks up from the checkpoint."""
    job = _active_job(db, run) if run.status == "running" else None
    if job is None or not job_control.cancel(job.id):
        raise ValueError("Only a stage that is running right now can be cancelled.")
    job.status = "cancelled"
    db.commit()
    return run


def delete_run(db: Session, run: PipelineRun) -> None:
    """Remove the run's history. Its video stays in the Content library."""
    if run.status == "running":
        raise ValueError("Cancel the running stage before deleting this run.")
    db.delete(run)
    db.commit()


def run_to_dict(run: PipelineRun, asset: ContentAsset | None = None, job_status: str = "") -> dict:
    ck = json.loads(run.checkpoint or "{}")
    return {
        "id": run.id,
        "stage": run.stage.value,
        "status": run.status,
        "title": asset.title if asset else (ck.get("research", {}).get("topic") or ck.get("topic") or "Untitled"),
        "asset_id": run.asset_id,
        "idea_id": run.idea_id,
        "hold": ck.get("hold", ""),
        "error": run.error,
        "providers": ck.get("providers", {}),
        "next_run_at": as_utc(run.next_run_at).isoformat() if run.next_run_at else None,
        "job_status": job_status,  # "paused" while the running stage is frozen
        "lesson": run.lesson,
        "performance": run.performance,
        "approved_by": asset.approved_by if asset and asset.approved_at else "",
        "copyright_status": asset.copyright_check.status if asset and asset.copyright_check else "",
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }
